"""Ad pressure (app/ad_pressure.py): the sponsored share of a phrase's newest Amazon search, and the upside cards that show it, in both
markets (the share is shown, never scored)."""

import uuid
from datetime import timedelta

import pytest

from app import ad_pressure
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.routers import upside as upside_router
from tests.test_upside import add_listing, market, user  # noqa: F401  (market is a fixture)


@pytest.mark.parametrize("organic, sponsored, share", [(10, 0, 0.0), (6, 4, 0.4), (40, 20, 0.333), (9, 0, None), (5, 4, None)])
def test_the_share_is_sponsored_over_all_listings_and_needs_ten_listings(organic, sponsored, share):
    assert ad_pressure.sponsored_share(organic, sponsored) == share


def test_a_negative_count_is_a_bug_not_a_share():
    with pytest.raises(ValueError):
        ad_pressure.sponsored_share(-1, 3)


async def add_search(admin_conn, phrase, days_ago, organic, sponsored):
    """One Amazon search of `phrase`: `organic` organic listings and `sponsored` ads, `days_ago` days ago."""
    tag = uuid.uuid4().hex[:5].upper()
    for i in range(organic):
        await add_listing(admin_conn, phrase, f"O{tag}{i:04d}", days_ago, None, None)
    for i in range(sponsored):
        await admin_conn.execute("INSERT INTO amazon_sponsored_snapshots (captured_on, phrase, asin, page_rank) VALUES (current_date - $1::int, $2, $3, $4)",
                                 days_ago, phrase, f"S{tag}{i:04d}", i + 1)


@pytest.fixture
async def searches(admin_conn):
    phrases = {k: f"zzads {k} {uuid.uuid4().hex[:6]}" for k in ("crowded", "thin", "old")}
    await add_search(admin_conn, phrases["crowded"], 8, 20, 0)  # an older search of the same phrase: not read
    await add_search(admin_conn, phrases["crowded"], 1, 12, 8)
    await add_search(admin_conn, phrases["thin"], 1, 5, 2)  # too few listings
    await add_search(admin_conn, phrases["old"], 40, 20, 10)  # outside the window
    yield phrases
    await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = ANY($1)", list(phrases.values()))
    await admin_conn.execute("DELETE FROM amazon_sponsored_snapshots WHERE phrase = ANY($1)", list(phrases.values()))


async def test_the_newest_search_in_the_window_counts_and_thin_or_old_searches_are_left_out(searches, admin_conn):
    today = await admin_conn.fetchval("SELECT current_date")  # the rows are dated by the database's clock
    async with fresh_worker_session() as db:
        out = await ad_pressure.amazon_ad_pressure(db, set(searches.values()), today - timedelta(days=21))
    assert set(out) == {searches["crowded"]}
    crowded = out[searches["crowded"]]
    assert (crowded.sponsored, crowded.results, crowded.share) == (8, 20, 0.4)
    assert crowded.captured_on == today - timedelta(days=1)


async def test_days_before_sponsored_rows_were_collected_are_not_read_as_zero_ads(admin_conn):
    today = await admin_conn.fetchval("SELECT current_date")
    first = await admin_conn.fetchval("SELECT min(captured_on) FROM amazon_sponsored_snapshots")
    if first is not None and first <= today - timedelta(days=5):
        pytest.skip("sponsored rows already go back further than this test can place a search before them")
    phrase = f"zzads before {uuid.uuid4().hex[:6]}"
    await admin_conn.execute("INSERT INTO amazon_sponsored_snapshots (captured_on, phrase, asin, page_rank) "
                             "VALUES (current_date - 5, $1, 'SZZFIRST00', 1)", f"{phrase} anchor")  # collection starts 5 days ago
    await add_search(admin_conn, phrase, 6, 15, 0)  # a search the day before: its ads were not collected
    try:
        async with fresh_worker_session() as db:
            assert await ad_pressure.amazon_ad_pressure(db, {phrase}, today - timedelta(days=21)) == {}
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)
        await admin_conn.execute("DELETE FROM amazon_sponsored_snapshots WHERE phrase = $1", f"{phrase} anchor")


@pytest.mark.parametrize("country", ["US", "IN"])
async def test_upside_cards_show_the_ad_pressure_of_their_phrase_in_both_markets(market, admin_conn, monkeypatch, country):  # noqa: F811
    monkeypatch.setattr(settings, "market", country)
    idea = await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", market["asins"]["FAST"])
    await add_search(admin_conn, idea, 0, 7, 3)  # with the fixture's 2 listings today: 9 organic + 3 sponsored
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, market["a"])
            by = {i.asin: i for i in (await upside_router.upside(user(market["a"]), db)).items}
        fast, chart = by[market["asins"]["FAST"]], by[market["asins"]["CHRT"]]
        assert (fast.ad_pressure.phrase, fast.ad_pressure.sponsored, fast.ad_pressure.results, fast.ad_pressure.share) == (idea, 3, 12, 0.25)
        assert chart.ad_pressure is None  # its title names no searched phrase
        assert fast.score == round(sum(50 if p is None else p for p in (fast.sales_speed, fast.virality)) / 2)  # not in the score
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1 AND asin LIKE 'O%'", idea)
        await admin_conn.execute("DELETE FROM amazon_sponsored_snapshots WHERE phrase = $1", idea)


async def test_list_pages_count_only_where_the_collector_keeps_the_ad_label(admin_conn):
    """Flipkart pages our collector reads mark every ad "Sponsored"; the scraper's rows drop the label, so they would read as 0% ads."""
    query = f"zzads list {uuid.uuid4().hex[:6]}"
    for source in ("collector", "scraper"):
        for i in range(12):
            await admin_conn.execute(
                "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, "
                "currency, badges, url, source) VALUES ('flipkart', 'IN', current_date, 'category', $1, $2, $3, 't', 1, 'INR', $4, 'u', $5)",
                query, i + 1, f"{source}{i}", ["Sponsored"] if source == "collector" and i < 4 else [], source)
    try:
        today = await admin_conn.fetchval("SELECT current_date")
        async with fresh_worker_session() as db:
            got = await ad_pressure.listing_ad_pressure(db, {("flipkart", query)}, "IN", today - timedelta(days=21))
            assert await ad_pressure.listing_ad_pressure(db, {("flipkart", query)}, "US", today - timedelta(days=21)) == {}
        assert (got[("flipkart", query)].sponsored, got[("flipkart", query)].results, got[("flipkart", query)].share) == (4, 12, 0.333)
    finally:
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = $1", query)
