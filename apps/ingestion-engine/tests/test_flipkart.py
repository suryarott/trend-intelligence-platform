"""Flipkart category listings (app/connectors/flipkart.py and the daily task): parsing the page's state JSON, robots.txt, refused pages, and the
task's stops. Page shape from real category pages read 2026-10-28 (pageDataV4 -> page -> data -> widgets -> products -> productInfo.value)."""

import asyncio
import json
from datetime import date
from decimal import Decimal

import httpx
import pytest

from app import tasks
from app.config import settings
from app.connectors import flipkart as fk

DAY = date(2026, 10, 28)


def card(pid, title="Women Floral Print Straight Kurta", price=405, mrp=999, rating=(4.2, 812), stock="IN_STOCK", ad=False, tags=()):
    info = {"id": pid, "titles": {"title": title}, "productBrand": "Bakarni",
            "pricing": {"finalPrice": {"value": price, "currency": "INR"}, "mrp": {"value": mrp, "currency": "INR"}} if price is not None else {},
            "rating": {"average": rating[0], "count": rating[1]}, "availability": {"displayState": stock},
            "baseUrl": f"/bakarni-kurta/p/itm{pid.lower()}?pid={pid}&lid=LST{pid}&marketplace=FLIPKART",
            "media": {"images": [{"url": "https://rukminim2.flixcart.com/image/{@width}/{@height}/x.jpeg?q={@quality}"}]},
            "productCardTagDetails": [{"text": t} for t in tags]}
    return {"productInfo": {"value": info}, **({"adInfo": {"campaign": "x"}} if ad else {})}


def page(*widgets_by_slot) -> str:
    data = {slot: [{"widget": {"data": {"products": cards}}} for cards in groups] for slot, groups in widgets_by_slot}
    data["10001"] = [{"widget": {"data": {"title": "Filters"}}}]  # a non-product widget
    state = {"pageDataV4": {"page": {"data": data}}}
    return f"<html><script>window.__INITIAL_STATE__ = {json.dumps(state)};</script><body>…</body></html>"


SAMPLE = page(("10003", [[card("KTA1"), card("KTA2", ad=True, tags=["Bestseller"])], [card("KTA3", price=None), card("KTA1")]]),
              ("10004", [[card("KTA4", stock="OUT_OF_STOCK", rating=(0, 0))]]))


def test_products_come_out_in_page_order_with_clean_facts_and_sponsored_cards_labelled():
    rows = fk.parse_listing(SAMPLE, "Women's kurtas and kurtis", DAY)
    assert [(r["rank"], r["product_id"]) for r in rows] == [(1, "KTA1"), (2, "KTA2"), (3, "KTA4")]  # no price and a repeat are left out
    first = rows[0]
    assert (first["price"], first["mrp"], first["rating"], first["rating_count"], first["in_stock"]) == (Decimal("405"), Decimal("999"), Decimal("4.2"), 812, True)
    assert first["url"] == "https://www.flipkart.com/bakarni-kurta/p/itmkta1?pid=KTA1"  # listing and tracking parameters dropped
    assert first["image_url"] == "https://rukminim2.flixcart.com/image/416/416/x.jpeg?q=70"
    assert (first["marketplace"], first["country"], first["page_type"], first["source"], first["city"], first["currency"]) == ("flipkart", "IN", "category", "collector", "", "INR")
    assert rows[1]["badges"] == ["Sponsored", "Bestseller"]
    assert (rows[2]["in_stock"], rows[2]["rating"], rows[2]["rating_count"]) == (False, None, None)  # no ratings yet is not a 0-star rating


def test_the_prices_list_shape_gives_the_price_paid_and_the_struck_out_mrp():
    # Live 2026-10-28: some pages carry only `prices` (an A/B test), the struck-out selling price being the MRP.
    variant = card("KTB1")
    variant["productInfo"]["value"]["pricing"] = {"prices": [{"name": "Selling Price", "value": 999, "currency": "INR", "strikeOff": True},
                                                             {"name": "Special Price", "value": 405, "currency": "INR", "strikeOff": False}]}
    (row,) = fk.parse_listing(page(("10003", [[variant]])), "q", DAY)
    assert (row["price"], row["mrp"], row["currency"]) == (Decimal("405"), Decimal("999"), "INR")
    only_price = card("KTB2")
    only_price["productInfo"]["value"]["pricing"] = {"prices": [{"value": 249, "currency": "INR", "strikeOff": False}]}
    (row,) = fk.parse_listing(page(("10003", [[only_price]])), "q", DAY)
    assert (row["price"], row["mrp"]) == (Decimal("249"), None)


def test_a_page_without_its_state_json_gives_nothing():
    assert fk.parse_listing("<html>Access Denied</html>", "q", DAY) == []
    assert fk.parse_listing("<script>window.__INITIAL_STATE__ = {not json};</script>", "q", DAY) == []


ROBOTS = "User-agent: *\nDisallow: /search?\nDisallow: */~cs-*\n"
CATS = [{"query": "Kurtis", "url": "https://www.flipkart.com/womens-kurtas-kurtis/pr?sid=clo,cfv,cib,rkt"},
        {"query": "Sarees", "url": "https://www.flipkart.com/womens-sarees/pr?sid=clo,8on,zpd,9og"},
        {"query": "Search page", "url": "https://www.flipkart.com/search?q=kurti"}]


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(settings, "flipkart_page_gap_seconds", 0)
    monkeypatch.setattr(settings, "firecrawl_api_key", "")
    seen = []

    def handler(request):
        seen.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS)
        if "kurtas" in request.url.path:
            return httpx.Response(200, text=SAMPLE)
        return httpx.Response(403, text="<html>Access Denied</html>")
    real = httpx.AsyncClient
    monkeypatch.setattr(fk.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return seen


def test_robots_txt_first_a_disallowed_page_never_fetched_and_a_refused_page_counted(fake):
    result = asyncio.run(fk.fetch_categories(CATS, DAY))
    assert result.read == ["Kurtis"] and len(result.rows) == 3
    assert result.failed == ["Sarees: HTTP 403", "Search page: disallowed by robots.txt"]
    assert fake[0] == "https://www.flipkart.com/robots.txt" and not any("/search" in u for u in fake)


def test_a_lean_page_is_read_once_more_and_the_richer_copy_kept(monkeypatch):
    lean_card = card("KTL1")
    for k in ("productBrand", "rating", "availability"):
        lean_card["productInfo"]["value"].pop(k)
    lean_page, rich_page = page(("10003", [[lean_card]])), page(("10003", [[card("KTL1")]]))
    monkeypatch.setattr(settings, "flipkart_page_gap_seconds", 0)
    monkeypatch.setattr(settings, "firecrawl_api_key", "")
    served = iter([lean_page, rich_page])
    real = httpx.AsyncClient

    def handler(request):
        return httpx.Response(200, text=ROBOTS if request.url.path == "/robots.txt" else next(served))
    monkeypatch.setattr(fk.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    result = asyncio.run(fk.fetch_categories(CATS[:1], DAY))
    assert result.lean_retries == 1 and (result.rows[0]["brand"], result.rows[0]["rating_count"]) == ("Bakarni", 812)
    assert fk.lean(fk.parse_listing(lean_page, "q", DAY)) and not fk.lean(result.rows)


def test_the_brand_falls_back_to_the_cards_brand_line():
    c = card("KTS1")
    c["productInfo"]["value"].pop("productBrand")
    c["productInfo"]["value"]["titles"]["superTitle"] = "Allen Solly"
    assert fk.parse_listing(page(("10003", [[c]])), "q", DAY)[0]["brand"] == "Allen Solly"


def test_the_default_categories_are_the_owners_india_list():
    assert [c["query"] for c in fk.categories()] == ["Women's kurtas and kurtis", "Women's sarees", "Men's t-shirts", "Home decor",
                                                     "Beauty and grooming", "Makeup"]


def test_the_task_does_nothing_while_off_outside_india_or_switched_off(monkeypatch):
    monkeypatch.setattr(settings, "flipkart_collector_enabled", False)
    assert asyncio.run(tasks._run_flipkart_listings()) == {"skipped_disabled": True}
    monkeypatch.setattr(settings, "flipkart_collector_enabled", True)
    monkeypatch.setattr(settings, "market", "US")
    assert "India only" in asyncio.run(tasks._run_flipkart_listings())["reason"]
    monkeypatch.setattr(settings, "market", "IN")

    async def off(name):
        return False
    monkeypatch.setattr(tasks, "switch_is_on", off)
    assert asyncio.run(tasks._run_flipkart_listings()) == {"skipped_disabled": True}


def test_the_collector_runs_daily_at_04_15_utc():
    from app.celery_app import celery_app
    s = celery_app.conf.beat_schedule["run-flipkart-listings"]
    assert s["task"] == "app.tasks.run_flipkart_listings" and sorted(s["schedule"].hour) == [4] and sorted(s["schedule"].minute) == [15]
