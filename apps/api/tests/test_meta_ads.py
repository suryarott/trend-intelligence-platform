"""Meta ads (app/meta_ads.py): the brands running Facebook and Instagram ads for a phrase, from its newest Ad Library search in the server's
own country, on the upside cards and the market discovery categories, in both markets (shown, never scored)."""

import uuid
from datetime import date, timedelta

import httpx
import pytest

from app import meta_ads
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.routers import upside as upside_router
from tests.test_market_discovery import headers
from tests.test_switches import user_token
from tests.test_upside import market, user  # noqa: F401  (market is a fixture)

DAY = date(2026, 11, 26)


def test_brands_are_counted_once_ranked_by_ads_and_new_when_their_first_ad_started_this_week():
    out = meta_ads.summarise("cat litter", "US", DAY, 4100, [
        ("p1", "Brand A", DAY - timedelta(days=30)), ("p1", "Brand A", DAY - timedelta(days=2)),  # an old brand with a new ad: not new
        ("p2", "Brand B", DAY - timedelta(days=3)), ("p2", "Brand B", None),
        ("p3", "brand c", DAY - timedelta(days=7)),  # 7 days ago is still this week
        (None, "No Page", DAY - timedelta(days=8)),  # no page id: counted by its name, with no link
    ])
    assert (out.ads, out.advertisers, out.new_advertisers, out.reported_total) == (6, 4, 2, 4100)
    assert [(b.name, b.ads) for b in out.top] == [("Brand A", 2), ("Brand B", 2), ("brand c", 1), ("No Page", 1)]
    assert out.top[0].url == "https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country=US&view_all_page_id=p1"
    assert out.top[3].url is None


def test_only_the_top_five_brands_are_listed_and_a_search_with_no_ads_says_none():
    out = meta_ads.summarise("saree", "IN", DAY, None, [(f"p{i}", f"Brand {i}", None) for i in range(8)])
    assert (out.advertisers, len(out.top), out.top[0].url.endswith("country=IN&view_all_page_id=p0")) == (8, 5, True)
    empty = meta_ads.summarise("saree", "IN", DAY, 0, [])
    assert (empty.ads, empty.advertisers, empty.new_advertisers, empty.top) == (0, 0, 0, [])


@pytest.mark.parametrize("country", ["US", "IN"])
def test_the_scrapers_count_joins_the_brand_search_or_stands_alone_without_brands(country):
    searched = meta_ads.summarise("Saree", country, DAY, 40, [("p1", "Brand A", None)])
    joined = meta_ads.with_count(searched, "Saree", country, (DAY + timedelta(days=1), 52))
    assert (joined.advertisers, joined.brands_searched, joined.active_ads, joined.active_ads_on) == (1, True, 52, DAY + timedelta(days=1))
    alone = meta_ads.with_count(None, "Saree", country, (DAY, 0))
    assert (alone.brands_searched, alone.active_ads, alone.advertisers, alone.top, alone.country) == (False, 0, 0, [], country)
    assert meta_ads.with_count(searched, "Saree", country, None) is searched
    assert meta_ads.with_count(None, "Saree", country, None) is None


async def test_a_phrase_only_the_scraper_counted_is_shown_with_its_count_in_this_market(admin_conn):
    phrase = f"zzmeta Lamp {uuid.uuid4().hex[:6]}"
    await admin_conn.execute("INSERT INTO meta_ad_counts (captured_on, country, phrase, ad_count) VALUES (current_date - 1, 'IN', $1, 31), "
                             "(current_date - 3, 'IN', $1, 5), (current_date - 1, 'US', $1, 999)", phrase.lower())
    try:
        today = await admin_conn.fetchval("SELECT current_date")
        async with fresh_worker_session() as db:
            out = await meta_ads.meta_ads(db, {phrase}, "IN", today - timedelta(days=14))
        ads = out[phrase]
        assert (ads.brands_searched, ads.active_ads, ads.active_ads_on, ads.country) == (False, 31, today - timedelta(days=1), "IN")
    finally:
        await admin_conn.execute("DELETE FROM meta_ad_counts WHERE phrase = $1", phrase.lower())


async def add_search(admin_conn, phrase, country, days_ago, brands):
    """One Ad Library search of `phrase` in `country`, `days_ago` days ago, with one active ad per brand name in `brands`."""
    await admin_conn.execute("INSERT INTO meta_ad_searches (captured_on, country, phrase, ads_returned) VALUES (current_date - $1::int, $2, $3, $4)",
                             days_ago, country, phrase, len(brands))
    for i, brand in enumerate(brands):
        await admin_conn.execute(
            "INSERT INTO meta_ad_snapshots (captured_on, country, phrase, ad_id, page_id, page_name, started_on) "
            "VALUES (current_date - $1::int, $2, $3, $4, $5, $6, current_date - $1::int - 1)", days_ago, country, phrase, f"ad{i}", f"p-{brand}", brand)


async def clean(admin_conn, phrases):
    await admin_conn.execute("DELETE FROM meta_ad_snapshots WHERE phrase = ANY($1)", list(phrases))
    await admin_conn.execute("DELETE FROM meta_ad_searches WHERE phrase = ANY($1)", list(phrases))


async def test_the_newest_search_in_the_country_and_window_is_read_and_an_empty_search_reads_as_no_brands(admin_conn):
    phrases = {k: f"zzmeta {k} {uuid.uuid4().hex[:6]}" for k in ("busy", "quiet", "old", "elsewhere")}
    await add_search(admin_conn, phrases["busy"], "US", 9, ["Old Brand"])  # an older search of the same phrase: not read
    await add_search(admin_conn, phrases["busy"], "US", 1, ["Brand A", "Brand B"])
    await add_search(admin_conn, phrases["quiet"], "US", 1, [])
    await add_search(admin_conn, phrases["old"], "US", 30, ["Brand A"])  # outside the window
    await add_search(admin_conn, phrases["elsewhere"], "IN", 1, ["Brand A"])  # the other market
    try:
        today = await admin_conn.fetchval("SELECT current_date")
        async with fresh_worker_session() as db:
            out = await meta_ads.meta_ads(db, set(phrases.values()), "US", today - timedelta(days=14))
        assert set(out) == {phrases["busy"], phrases["quiet"]}
        busy = out[phrases["busy"]]
        assert (busy.captured_on, busy.advertisers, busy.new_advertisers, [b.name for b in busy.top]) == (today - timedelta(days=1), 2, 2, ["Brand A", "Brand B"])
        assert (out[phrases["quiet"]].ads, out[phrases["quiet"]].advertisers) == (0, 0)
    finally:
        await clean(admin_conn, phrases.values())


@pytest.mark.parametrize("country", ["US", "IN"])
async def test_upside_cards_show_the_brands_advertising_their_phrase_in_both_markets(market, admin_conn, monkeypatch, country):  # noqa: F811
    monkeypatch.setattr(settings, "market", country)
    idea = await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", market["asins"]["FAST"])
    await add_search(admin_conn, idea, country, 0, ["Brand A"])
    await add_search(admin_conn, idea, "IN" if country == "US" else "US", 0, ["Other Market Brand", "Another"])  # never read here
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, market["a"])
            by = {i.asin: i for i in (await upside_router.upside(user(market["a"]), db)).items}
        fast = by[market["asins"]["FAST"]]
        assert (fast.meta_ads.country, fast.meta_ads.advertisers, [b.name for b in fast.meta_ads.top]) == (country, 1, ["Brand A"])
        assert fast.score == round(sum(50 if p is None else p for p in (fast.sales_speed, fast.virality)) / 2)  # not in the score
    finally:
        await clean(admin_conn, [idea])


async def test_market_discovery_categories_show_the_brands_advertising_them(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "market", "IN")
    org = await make_org()
    _, token = await user_token(admin_conn, org, "client_admin")
    phrase = f"zzmeta saree {uuid.uuid4().hex[:6]}"
    await add_search(admin_conn, phrase, "IN", 2, ["Brand A", "Brand B", "Brand A"])
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.post("/market-discovery/categories", json={"phrase": "unsearched idea"}, headers=headers(token))).status_code == 201
            assert (await client.post("/market-discovery/categories", json={"phrase": phrase}, headers=headers(token))).status_code == 201
            listed = {c["phrase"]: c for c in (await client.get("/market-discovery/categories", headers=headers(token))).json()["categories"]}
        assert listed["unsearched idea"]["meta_ads"] is None
        ads = listed[phrase]["meta_ads"]
        assert (ads["country"], ads["advertisers"], ads["ads"], [b["name"] for b in ads["top"]]) == ("IN", 2, 3, ["Brand A", "Brand B"])
    finally:
        await clean(admin_conn, [phrase])


async def test_the_scrapers_top_ads_name_the_brands_until_the_paid_search_has_read_the_phrase(admin_conn):
    phrase, today = f"zzmeta Fryer {uuid.uuid4().hex[:6]}", await admin_conn.fetchval("SELECT current_date")
    for day, country, ad, brand in ((1, "US", "1", "Brand A"), (1, "US", "2", "Brand A"), (1, "US", "3", "Brand B"), (3, "US", "4", "Old Brand"),
                                    (1, "IN", "5", "Other Market")):
        await admin_conn.execute("INSERT INTO meta_top_ads (captured_on, country, phrase, ad_id, page_id, page_name, started_on) "
                                 "VALUES (current_date - $1::int, $2, $3, $4, $5, $5, current_date - 40)", day, country, phrase.lower(), ad, brand)
    await admin_conn.execute("INSERT INTO meta_ad_counts (captured_on, country, phrase, ad_count) VALUES (current_date, 'US', $1, 87)", phrase.lower())

    async def read():
        async with fresh_worker_session() as db:
            return (await meta_ads.meta_ads(db, {phrase}, "US", today - timedelta(days=14)))[phrase]
    try:
        ads = await read()
        assert (ads.phrase, ads.brands_searched, ads.ads, ads.active_ads, ads.captured_on) == (phrase, True, 3, 87, today - timedelta(days=1))
        assert [(b.name, b.ads) for b in ads.top] == [("Brand A", 2), ("Brand B", 1)]
        await add_search(admin_conn, phrase, "US", 2, ["Paid Brand"])
        assert [b.name for b in (await read()).top] == ["Paid Brand"]
    finally:
        await clean(admin_conn, [phrase])
        await admin_conn.execute("DELETE FROM meta_top_ads WHERE phrase = $1", phrase.lower())
        await admin_conn.execute("DELETE FROM meta_ad_counts WHERE phrase = $1", phrase.lower())
