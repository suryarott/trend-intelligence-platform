"""Trending by category (app/category_charts.py, /market-discovery/charts): the Amazon departments with chart readings in the server's market,
and one department's Best Sellers with each product's movement and velocity against the reading a week or more older, its New Releases,
and Amazon's "bought in the past month" where a search snapshot showed the product. Both markets: amazon.com rows never show on an India
server and the other way round."""

import random
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest

from app import category_charts
from app.category_charts import (TrendingItem, build_categories, build_trending, compared_day, label_for, page_facts, with_page,
                                 with_velocity)
from app.pricing_markets import MARKETS
from tests.test_switches import user_token

NEW, WEEK_AGO = date(2026, 11, 28), date(2026, 11, 21)


def chart_row(asin, rank, day, reviews=100, price="19.99"):
    return {"captured_on": day, "rank": rank, "product_id": asin, "title": f"Product {asin}", "price": Decimal(price), "currency": "USD",
            "rating": Decimal("4.5"), "rating_count": reviews, "url": f"https://www.amazon.com/dp/{asin}", "image_url": None}


# --- the comparison (no database) ------------------------------------------------------------------------------------------------


def test_movement_and_velocity_are_measured_against_the_reading_a_week_older():
    result = build_trending("kitchen", "Kitchen & Dining", ([
        chart_row("B000000001", 1, NEW, reviews=870), chart_row("B000000002", 2, NEW, reviews=50), chart_row("B000000003", 3, NEW, reviews=400),
        chart_row("B000000001", 15, WEEK_AGO, reviews=800), chart_row("B000000003", 1, WEEK_AGO, reviews=420), chart_row("B000000009", 2, WEEK_AGO),
    ], NEW, WEEK_AGO), ([], None, None), {"B000000001": 2000})
    one, two, three = result.best_sellers
    assert (one.previous_rank, one.rank_change, one.places_per_week, one.reviews_per_day, one.new_on_chart) == (15, 14, 14.0, 10.0, False)
    assert (two.rank_change, two.reviews_per_day, two.new_on_chart) == (None, None, True)  # not on the chart a week ago
    assert (three.rank_change, three.places_per_week) == (-2, -2.0)
    assert three.reviews_per_day is None  # Amazon's count went down (merged or removed ratings): no pace rather than a negative one
    assert (one.bought_past_month, two.bought_past_month) == (2000, None)
    assert "B000000009" not in {i.asin for i in result.best_sellers}  # left the chart
    assert (result.captured_on, result.previous_on) == (NEW, WEEK_AGO)


def test_without_an_older_reading_nothing_is_compared_or_called_new():
    result = build_trending("kitchen", "Kitchen", ([chart_row("B000000001", 1, NEW)], NEW, None), ([], None, None), {})
    (item,) = result.best_sellers
    assert (item.rank_change, item.places_per_week, item.reviews_per_day, item.new_on_chart) == (None, None, None, False)


def test_new_releases_move_against_their_own_older_reading():
    result = build_trending("kitchen", "Kitchen", ([], None, None),
                            ([chart_row("B00000000N", 2, NEW, reviews=40), chart_row("B00000000N", 30, WEEK_AGO, reviews=5)], NEW, WEEK_AGO), {})
    (item,) = result.new_releases
    assert (item.rank_change, item.reviews_per_day, result.new_releases_previous_on, result.best_sellers) == (28, 5.0, WEEK_AGO, [])


def test_velocity_scales_to_a_week_over_a_longer_span():
    item = build_trending("x", "X", ([chart_row("B000000001", 5, NEW)], NEW, None), ([], None, None), {}).best_sellers[0]
    moved = with_velocity(item, {"rank": 33, "rating_count": 72}, 14)
    assert (moved.rank_change, moved.places_per_week, moved.reviews_per_day) == (28, 14.0, 2.0)


def test_the_compared_reading_is_the_newest_one_at_least_a_week_older():
    days = [NEW - timedelta(days=n) for n in (0, 1, 3, 6, 7, 8, 14)]
    assert compared_day(days) == NEW - timedelta(days=7)
    assert compared_day([NEW, NEW - timedelta(days=6)]) is None
    assert compared_day([]) is None


def test_departments_pair_their_two_lists_and_unknown_codes_read_as_words():
    rows = [
        {"query": "bestsellers/kitchen", "page_type": "bestseller", "readings": 3, "latest_on": WEEK_AGO},
        {"query": "new-releases/kitchen", "page_type": "new_arrivals", "readings": 1, "latest_on": NEW},
        {"query": "new-releases/pet-food", "page_type": "new_arrivals", "readings": 1, "latest_on": NEW},
        {"query": "movers-and-shakers/kitchen", "page_type": "bestseller", "readings": 1, "latest_on": NEW},  # not a list we read
    ]
    kitchen, pets = build_categories(rows, "IN")
    assert (kitchen.path, kitchen.label, kitchen.readings, kitchen.latest_on, kitchen.has_best_sellers, kitchen.has_new_releases) == (
        "kitchen", "Home & Kitchen", 3, NEW, True, True)
    assert (pets.label, pets.readings, pets.has_best_sellers) == ("Pet food", 0, False)
    assert label_for("US", "kitchen") == "Kitchen & Dining"  # the same code is named per market


@pytest.mark.parametrize("path", ["", "../etc", "kitchen/abc", "KITCHEN", "kitchen/1/2", "bestsellers/kitchen?x"])
def test_only_chart_paths_are_accepted(path):
    assert category_charts.valid_path(path) is False


# --- the endpoints, per market (database) ----------------------------------------------------------------------------------------


def page_row(asin, day, bsr, bought=None, mrp=None, seller=None):
    return {"asin": asin, "captured_on": day, "bsr": bsr, "bsr_category": "Kitchen & Dining", "bought_past_month": bought,
            "mrp": Decimal(mrp) if mrp else None, "seller": seller}


def test_the_product_page_adds_its_rank_and_how_far_it_moved_in_a_week():
    facts = page_facts([page_row("A", NEW, 40, bought=5000, mrp="129.99", seller="Amazon.com"), page_row("A", NEW - timedelta(days=3), 60),
                        page_row("A", WEEK_AGO, 100), page_row("B", NEW, None), page_row("C", NEW, 7), page_row("C", WEEK_AGO, None)])
    assert facts["A"] == {"bsr": 40, "bsr_category": "Kitchen & Dining", "bsr_change": 60, "mrp": 129.99, "seller": "Amazon.com",
                          "bought_past_month": 5000}  # against the reading a week older, not the one 3 days older
    assert (facts["B"]["bsr"], facts["B"]["bsr_change"]) == (None, None)  # no rank on the page
    assert facts["C"]["bsr_change"] is None  # the older reading had no rank


def test_the_pages_bought_figure_wins_and_a_page_without_one_keeps_the_search_figure():
    item = TrendingItem(rank=1, asin="A", title="t", price=1.0, currency="USD", rating=None, reviews=None, url="u", bought_past_month=1000)
    assert with_page(item, page_facts([page_row("A", NEW, 40, bought=5000)])["A"]).bought_past_month == 5000
    kept = with_page(item, page_facts([page_row("A", NEW, 40)])["A"])
    assert (kept.bought_past_month, kept.bsr) == (1000, 40)
    assert with_page(item, None) == item


@pytest.fixture
async def chart_path(admin_conn):
    """A department code no other test uses, and its rows removed afterwards."""
    path = f"kitchen/{random.randint(10**8, 10**9)}"
    yield path
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query LIKE $1", f"%/{path}")
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", path)
    await admin_conn.execute("DELETE FROM bestseller_product_snapshots WHERE chart LIKE $1", f"%/{path}")


async def add_chart(admin_conn, country, kind, path, asin, rank, days_ago, reviews):
    page_type, currency = {"bestsellers": "bestseller", "new-releases": "new_arrivals"}[kind], {"US": "USD", "IN": "INR"}[country]
    await admin_conn.execute(
        "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency,"
        " rating, rating_count, url, source) VALUES ('amazon', $1, current_date - $2::int, $3, $4, $5, $6, $7, 499, $8, 4.2, $9, $10, 'scraper')",
        country, days_ago, page_type, f"{kind}/{path}", rank, asin, f"Item {asin}", currency, reviews, f"https://amazon/dp/{asin}")


def headers(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("country", ["US", "IN"])
async def test_a_client_sees_its_markets_departments_and_one_departments_trending_products(
        admin_conn, make_org, asgi_app, chart_path, monkeypatch, country):
    monkeypatch.setattr(category_charts, "HOME", MARKETS[country])
    other = "IN" if country == "US" else "US"
    await add_chart(admin_conn, country, "bestsellers", chart_path, "B0000000AA", 1, 0, 300)
    await add_chart(admin_conn, country, "bestsellers", chart_path, "B0000000AA", 9, 7, 230)
    await add_chart(admin_conn, country, "bestsellers", chart_path, "B0000000BB", 2, 0, 40)
    await add_chart(admin_conn, country, "bestsellers", chart_path, "B0000000AA", 4, 2, 290)  # too recent to compare against
    await add_chart(admin_conn, country, "new-releases", chart_path, "B0000000NN", 1, 0, 3)
    await add_chart(admin_conn, country, "new-releases", chart_path, "B0000000NN", 5, 8, 0)
    await add_chart(admin_conn, other, "bestsellers", chart_path, "B0000000ZZ", 1, 0, 5)  # the other market's chart
    await admin_conn.execute("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, bought_past_month) "
                             "VALUES (current_date - 3, $1, 'B0000000AA', 1, 1000), (current_date - 60, $1, 'B0000000BB', 1, 50)", chart_path)
    for days_ago, bsr, bought, place in ((0, 40, 5000, country), (8, 100, None, country), (0, 1, 9, other)):  # the other market's page
        await admin_conn.execute(
            "INSERT INTO bestseller_product_snapshots (country, captured_on, asin, chart, title, mrp, bought_past_month, bsr, bsr_category,"
            " seller, url) VALUES ($1, current_date - $2::int, 'B0000000AA', $3, 'Item', 599, $4, $5, 'Kitchen', 'Seller', 'https://amazon/x')",
            place, days_ago, f"bestsellers/{chart_path}", bought, bsr)
    _, token = await user_token(admin_conn, await make_org(), "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        listed = (await client.get("/market-discovery/charts", headers=headers(token))).json()
        (mine,) = [c for c in listed if c["path"] == chart_path]
        assert (mine["readings"], mine["has_best_sellers"], mine["has_new_releases"]) == (3, True, True)

        response = await client.get("/market-discovery/charts/trending", params={"category": chart_path}, headers=headers(token))
        assert response.status_code == 200
        body = response.json()
        assert body["previous_on"] == (date.today() - timedelta(days=7)).isoformat()
        aa, bb = body["best_sellers"]
        assert (aa["asin"], aa["rank_change"], aa["places_per_week"], aa["reviews_per_day"], aa["bought_past_month"]) == ("B0000000AA", 8, 8.0, 10.0, 5000)
        assert (aa["bsr"], aa["bsr_change"], aa["bsr_category"], aa["mrp"], aa["seller"]) == (40, 60, "Kitchen", 599.0, "Seller")
        assert bb["bsr"] is None  # no product page read
        assert aa["currency"] == {"US": "USD", "IN": "INR"}[country]
        assert (bb["new_on_chart"], bb["bought_past_month"]) == (True, None)  # its only "bought" figure is two months old
        assert [(i["asin"], i["rank_change"]) for i in body["new_releases"]] == [("B0000000NN", 4)]

        assert (await client.get("/market-discovery/charts/trending", params={"category": "kitchen/1"}, headers=headers(token))).status_code == 404
        assert (await client.get("/market-discovery/charts/trending", params={"category": "../x"}, headers=headers(token))).status_code == 422
        assert (await client.get("/market-discovery/charts")).status_code in (401, 403)
