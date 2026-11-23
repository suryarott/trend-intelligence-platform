"""Upside candidates from the other marketplaces of the server's market (app/marketplace_candidates.py): which rows belong to a client,
what is measured on them, how they show in the upside list with their own link and ad pressure, and the 28-day check of their picks,
in the US (Walmart) and in India (Flipkart)."""

import uuid
from datetime import date, timedelta

import pytest

from app import marketplace_candidates as mc
from app.config import settings
from app.upside import phrase_in_title
from tests.test_upside import market, read  # noqa: F401  (market is a fixture)

DAY = date(2026, 11, 23)


def row(marketplace="flipkart", page_type="category", query="Home decor", days_ago=0, rank=1, product_id="P1", title="Slow Feeder Bowl",
        rating_count=None):
    return mc.Row(marketplace=marketplace, page_type=page_type, query=query, captured_on=DAY - timedelta(days=days_ago), rank=rank,
                  product_id=product_id, title=title, price=299.0, rating_count=rating_count, url=f"https://{marketplace}.example/{product_id}",
                  image_url=None)


def pick(rows, ideas=frozenset({"slow feeder bowl"})):
    return mc.candidates(rows, set(ideas), 5, phrase_in_title)


def test_an_amazon_product_keeps_its_asin_and_others_are_keyed_by_marketplace():
    assert mc.key("amazon", "B000000001") == "B000000001"
    assert mc.key("flipkart", "BOWG5ZX") == "flipkart:BOWG5ZX"
    with pytest.raises(ValueError):
        mc.key("flipkart", "")


def test_a_search_row_belongs_to_the_idea_it_was_searched_for_and_a_list_row_to_the_idea_its_title_names():
    got = pick([row(page_type="search", query="slow feeder bowl", product_id="S1", title="Bowl for dogs"),
                row(product_id="L1", title="Pet Slow Feeder Bowl, steel"),
                row(product_id="L2", title="Ceramic vase"),  # names no idea: not this client's market
                row(page_type="search", query="vase", product_id="S2", title="Slow feeder bowl")])  # searched for another phrase
    assert set(got) == {"flipkart:S1", "flipkart:L1"}
    assert got["flipkart:S1"]["phrase"] == got["flipkart:L1"]["phrase"] == "slow feeder bowl"
    assert (got["flipkart:S1"]["chart"], got["flipkart:L1"]["chart"], got["flipkart:L1"]["chart_rank"]) == (None, "Flipkart · Home decor", 1)
    assert got["flipkart:L1"]["url"] == "https://flipkart.example/L1" and got["flipkart:L1"]["list"] == ("flipkart", "Home decor")


def test_places_climbed_ratings_a_day_and_new_on_the_list_are_measured_against_a_read_five_days_older():
    got = pick([row(product_id="UP", days_ago=7, rank=9, rating_count=100), row(product_id="UP", rank=2, rating_count=170),
                row(product_id="NEW", rank=5), row(product_id="OLD", days_ago=7, rank=4, title="Lamp"),
                row(product_id="RECENT", days_ago=2, rank=3, rating_count=10), row(product_id="RECENT", rank=3, rating_count=20)])
    up, new, recent = got["flipkart:UP"], got["flipkart:NEW"], got["flipkart:RECENT"]
    assert (up["chart_change"], up["reviews_per_day"], up["new_on_chart"]) == (7, 10.0, False)
    assert (new["chart_change"], new["new_on_chart"]) == (None, True)  # the list was read a week ago without it
    assert (recent["chart_change"], recent["reviews_per_day"], recent["new_on_chart"]) == (None, None, True)  # 2 days is too close to measure


def test_a_list_read_only_once_says_nothing_is_new():
    assert pick([row(product_id="ONLY")])["flipkart:ONLY"]["new_on_chart"] is False


MARKETS = {  # the server's market -> a marketplace of it that the scraper or our collector reads, and a row of the other market
    "US": ("walmart", "search", "USD", "flipkart"),
    "IN": ("flipkart", "category", "INR", "walmart"),
}


@pytest.mark.parametrize("country", ["US", "IN"])
async def test_the_upside_list_shows_the_markets_other_marketplaces_with_their_own_link(market, admin_conn, monkeypatch, country):  # noqa: F811
    monkeypatch.setattr(settings, "market", country)
    own, page_type, currency, other = MARKETS[country]
    idea = await admin_conn.fetchval("SELECT phrase FROM amazon_listing_snapshots WHERE asin = $1 LIMIT 1", market["asins"]["FAST"])
    tag = uuid.uuid4().hex[:8]
    query = idea if page_type == "search" else f"zz list {tag}"

    async def add(marketplace, country_code, product_id, rank, days_ago, badges=()):
        await admin_conn.execute(
            "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, "
            "currency, rating_count, badges, url, source) VALUES ($1, $2, current_date - $3::int, $4, $5, $6, $7, $8, 499, $9, $10, $11, $12, $13)",
            marketplace, country_code, days_ago, page_type, query, rank, product_id, f"Big {idea} for pets", currency, 50 + rank,
            list(badges), f"https://www.{marketplace}.example/p/{product_id}", "collector" if marketplace == "flipkart" else "scraper")

    await add(own, country, f"ZZ{tag}A", 3, 0)
    await add(own, country, f"ZZ{tag}A", 8, 7)  # climbed 5 places in a week
    for i in range(9):  # the rest of the page, 3 of them ads
        await add(own, country, f"ZZ{tag}F{i}", 10 + i, 0, ["Sponsored"] if i < 3 else [])
    await add(other, "US" if country == "IN" else "IN", f"ZZ{tag}X", 1, 0)  # the other market's site: never shown here
    try:
        by = {i.asin: i for i in (await read(market["a"])).items}
        item = by[f"{own}:ZZ{tag}A"]
        assert (item.marketplace, item.url, item.phrase, item.bought_past_month) == (own, f"https://www.{own}.example/p/ZZ{tag}A", idea, None)
        assert item.reviews_per_day is not None and item.sales_speed is not None
        assert f"{other}:ZZ{tag}X" not in by
        if page_type == "category":  # a list page: its place, the climb, and Flipkart's labelled ads
            assert (item.chart, item.chart_rank, item.chart_change) == (f"Flipkart · {query}", 3, 5)
            assert (item.ad_pressure.marketplace, item.ad_pressure.sponsored, item.ad_pressure.results, item.ad_pressure.share) == ("flipkart", 3, 10, 0.3)
        else:  # the scraper's search rows carry no ad label: no ad pressure rather than a false 0%
            assert item.chart is None and item.ad_pressure is None
        assert by[market["asins"]["FAST"]].marketplace == "amazon"
    finally:
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE product_id LIKE $1", f"ZZ{tag}%")


async def test_a_marketplace_pick_is_checked_against_its_best_place_on_that_marketplaces_newest_lists(market, admin_conn, monkeypatch):  # noqa: F811
    from app.tasks.upside_picks import check_upside_picks

    monkeypatch.setattr(settings, "market", "IN")
    org, tag = market["a"], uuid.uuid4().hex[:6].upper()
    await admin_conn.execute(  # the newest read of the list has the riser at #2; an older read had the gone one
        "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency, url, source) "
        "VALUES ('flipkart', 'IN', current_date - 1, 'category', $1, 2, $2, 'x', 1, 'INR', 'u', 'collector'), "
        "('flipkart', 'IN', current_date - 3, 'category', $1, 4, $3, 'x', 1, 'INR', 'u', 'collector')", f"zz {tag}", f"R{tag}", f"G{tag}")
    picks = {f"flipkart:R{tag}": 10, f"flipkart:G{tag}": 4, f"meesho:N{tag}": 5}  # key -> place then; meesho has no fresh list read
    for key, rank in picks.items():
        await admin_conn.execute("INSERT INTO upside_picks (organization_id, week, asin, title, position, score, parts, chart_rank) "
                                 "VALUES ($1, current_date - 35, $2, 'p', 1, 50, '{}', $3)", org, key, rank)
    try:
        await check_upside_picks()
        got = dict(await admin_conn.fetch("SELECT asin, outcome FROM upside_picks WHERE organization_id = $1", org))
        assert got == {f"flipkart:R{tag}": "rose", f"flipkart:G{tag}": "gone", f"meesho:N{tag}": "no_data"}
    finally:
        await admin_conn.execute("DELETE FROM upside_picks WHERE organization_id = $1", org)
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = $1", f"zz {tag}")
