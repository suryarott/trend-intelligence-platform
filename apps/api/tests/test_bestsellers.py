"""Best sellers in the client's market (app/bestsellers.py, migration 0068): the newest two weekly snapshots of each Amazon chart are compared,
each product shows how its rank moved, and a client sees the charts of the industries it chose."""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app import bestsellers as bs
from app.bestsellers import build_charts
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.models import Organization

OLD, PREV, NEW = date(2026, 9, 27), date(2026, 10, 4), date(2026, 10, 11)


def row(asin, rank, n, key="pet-supplies", label="Pet Supplies", industry="Pet Supplies", **over):
    day = {1: NEW, 2: PREV}[n]
    base = {"list_key": key, "list_label": label, "industry": industry, "captured_on": day, "n": n, "rank": rank, "asin": asin,
            "title": f"Product {asin}", "price": Decimal("22.99"), "rating": Decimal("4.4"), "reviews": 5237}
    return {**base, **over}


# --- the comparison (no database) ------------------------------------------------------------------------------------------------


def test_each_product_shows_how_far_it_moved_and_which_are_new_on_the_chart():
    (chart,) = build_charts([
        row("B000000003", 3, 1), row("B000000001", 1, 1, image_url="https://img/B000000001.jpg"), row("B000000004", 4, 1), row("B000000002", 2, 1),  # the newest snapshot, in no particular order
        row("B000000002", 1, 2), row("B000000001", 5, 2, price=Decimal("29.99")), row("B000000009", 3, 2),  # the one before: B3 and B4 were not there; B9 dropped off
    ], ["Pet Supplies"])
    by_asin = {i.asin: i for i in chart.items}
    assert [i.rank for i in chart.items] == [1, 2, 3, 4]
    assert (by_asin["B000000001"].previous_rank, by_asin["B000000001"].change, by_asin["B000000001"].new_on_chart) == (5, 4, False)  # climbed 4 places
    assert (by_asin["B000000002"].previous_rank, by_asin["B000000002"].change) == (1, -1)  # fell one place
    assert (by_asin["B000000003"].previous_rank, by_asin["B000000003"].change, by_asin["B000000003"].new_on_chart) == (None, None, True)
    assert by_asin["B000000004"].new_on_chart is True
    assert (by_asin["B000000001"].previous_price, by_asin["B000000003"].previous_price) == (29.99, None)  # last week's price, for price cuts
    assert by_asin["B000000001"].image_url == "https://img/B000000001.jpg" and by_asin["B000000002"].image_url is None
    assert "B000000009" not in by_asin  # a product that left the chart is not shown
    assert (chart.captured_on, chart.previous_on) == (NEW, PREV)


def test_with_one_snapshot_nothing_is_compared_and_nothing_is_called_new():
    (chart,) = build_charts([row("B000000001", 1, 1), row("B000000002", 2, 1)], ["Pet Supplies"])
    assert chart.previous_on is None
    assert [(i.previous_rank, i.change, i.new_on_chart) for i in chart.items] == [(None, None, False), (None, None, False)]


def test_a_product_that_held_its_place_has_a_change_of_zero_not_nothing():
    (chart,) = build_charts([row("B000000001", 3, 1), row("B000000001", 3, 2)], [])
    assert chart.items[0].change == 0 and chart.items[0].new_on_chart is False


def test_numbers_come_out_as_plain_numbers_with_a_product_link():
    (chart,) = build_charts([row("B000000001", 1, 1, price=None, rating=Decimal("4.7"), reviews=None)], [])
    item = chart.items[0]
    assert (item.price, item.rating, item.reviews) == (None, 4.7, None)
    assert item.url == "https://www.amazon.com/dp/B000000001"


def test_charts_come_in_the_order_the_client_chose_its_industries_then_by_name():
    rows = [
        row("B1", 1, 1, key="beauty", label="Beauty", industry="Beauty & Personal Care"),
        row("B2", 1, 1, key="pets-dogs", label="Dog supplies", industry="Pet Supplies"),
        row("B3", 1, 1, key="pets", label="Cat supplies", industry="Pet Supplies"),
        row("B4", 1, 1, key="toys", label="Toys", industry="Toys & Games"),
    ]
    charts = build_charts(rows, ["Pet Supplies", "Beauty & Personal Care"])
    assert [c.label for c in charts] == ["Cat supplies", "Dog supplies", "Beauty", "Toys"]  # an industry not chosen goes last


# --- from the database -----------------------------------------------------------------------------------------------------------


async def _snapshot(admin_conn, tag, day, products, industry):
    for asin, rank in products:
        await admin_conn.execute(
            "INSERT INTO amazon_bestseller_snapshots (captured_on, list_key, list_label, industry, rank, asin, title, price, rating, reviews) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, 19.99, 4.5, 100)", day, f"{tag}-chart", f"{tag} chart", industry, rank, asin, f"Product {asin}")


async def _charts_seen_by(org_id):
    """The charts a client sees: those of the industries it chose (Upside, Deals and the chart phrases all read them this way)."""
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        industries = await db.scalar(select(Organization.industries).where(Organization.id == org_id))
        return await bs.charts_for(db, list(industries or []))


async def test_only_the_newest_two_snapshots_are_compared_and_the_clients_industries_decide_which_charts_it_sees(admin_conn, make_org):
    tag = f"bs{uuid.uuid4().hex[:8]}"
    mine, other = f"Mine {tag}", f"Other {tag}"
    org_id = await make_org()
    try:
        await admin_conn.execute("UPDATE organizations SET industries = $1 WHERE id = $2", [mine], org_id)
        await _snapshot(admin_conn, tag, OLD, [("B000000009", 1), ("B000000001", 2)], mine)  # too old: ignored
        await _snapshot(admin_conn, tag, PREV, [("B000000001", 4), ("B000000002", 1)], mine)
        await _snapshot(admin_conn, tag, NEW, [("B000000001", 1), ("B000000003", 2)], mine)
        await admin_conn.execute(
            "INSERT INTO amazon_bestseller_snapshots (captured_on, list_key, list_label, industry, rank, asin, title) VALUES ($1, $2, 'x', $3, 1, 'B000000008', 't')",
            NEW, f"{tag}-other", other)  # a chart of an industry the client did not choose

        charts = await _charts_seen_by(org_id)
        assert [c.list_key for c in charts] == [f"{tag}-chart"]
        chart = charts[0]
        assert (chart.captured_on, chart.previous_on, chart.industry, chart.label) == (NEW, PREV, mine, f"{tag} chart")
        moved = {i.asin: (i.rank, i.previous_rank, i.change, i.new_on_chart) for i in chart.items}
        assert moved == {"B000000001": (1, 4, 3, False), "B000000003": (2, None, None, True)}  # B9 (oldest only) never appears; B2 left the chart
        assert (chart.items[0].price, chart.items[0].rating, chart.items[0].reviews) == (19.99, 4.5, 100)
    finally:
        await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE list_key LIKE $1", f"{tag}-%")


async def test_a_client_that_has_chosen_no_industries_sees_every_chart(admin_conn, make_org):
    tag = f"bs{uuid.uuid4().hex[:8]}"
    org_id = await make_org()
    try:
        await admin_conn.execute("UPDATE organizations SET industries = '{}' WHERE id = $1", org_id)
        await _snapshot(admin_conn, tag, NEW, [("B000000001", 1)], f"Some industry {tag}")
        assert f"{tag}-chart" in [c.list_key for c in await _charts_seen_by(org_id)]
    finally:
        await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE list_key LIKE $1", f"{tag}-%")


async def test_the_database_keeps_one_row_per_product_per_chart_per_day(admin_conn):
    import asyncpg
    import pytest

    tag = f"bs{uuid.uuid4().hex[:8]}"
    try:
        await _snapshot(admin_conn, tag, NEW, [("B000000001", 1)], "Pet Supplies")
        with pytest.raises(asyncpg.UniqueViolationError):
            await _snapshot(admin_conn, tag, NEW, [("B000000001", 2)], "Pet Supplies")
    finally:
        await admin_conn.execute("DELETE FROM amazon_bestseller_snapshots WHERE list_key LIKE $1", f"{tag}-%")


# --- the scraper's charts, both markets ---------------------------------------------------------------------------------------------


def test_every_scraper_chart_maps_to_an_industry_clients_can_choose_in_its_market():
    from app.market_ideas import INDIA_INDUSTRY_IDEAS, INDUSTRY_IDEAS
    for country, charts in bs.CHART_INDUSTRIES.items():
        allowed = set(INDUSTRY_IDEAS) | (set(INDIA_INDUSTRY_IDEAS) if country == "IN" else set())
        assert set(charts.values()) <= allowed, country
        assert all(key.startswith("bestsellers/") for key in charts)


def test_the_clients_industries_pick_the_scraper_charts_and_none_chosen_means_all():
    assert bs.scraper_chart_keys("IN", ["Pet Supplies"]) == {"bestsellers/pet-supplies": "Pet Supplies"}
    assert len(bs.scraper_chart_keys("US", [])) == len(bs.CHART_INDUSTRIES["US"])
    assert bs.scraper_chart_keys("XX", []) == {}


def test_scraper_rows_get_the_department_name_and_the_scraper_wins_over_apify_for_an_industry():
    keys = bs.scraper_chart_keys("IN", [])
    rows = bs.label_scraper_rows([{"list_key": "bestsellers/kitchen", "asin": "B1"}, {"list_key": "bestsellers/unknown", "asin": "B2"}], "IN", keys)
    assert rows == [{"list_key": "bestsellers/kitchen", "asin": "B1", "list_label": "Home & Kitchen", "industry": "Home Goods & Furniture"}]
    apify = [row("B3", 1, 1, key="kitchen", industry="Home Goods & Furniture"), row("B4", 1, 1)]
    assert [r["asin"] for r in bs.without_covered_industries(apify, rows)] == ["B4"]


async def _scraper_chart(admin_conn, country, code, days_ago, ranked):
    for rank, asin in enumerate(ranked, 1):
        await admin_conn.execute(
            "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency,"
            " rating, rating_count, url, source) VALUES ('amazon', $1, current_date - $2::int, 'bestseller', $3, $4, $5, $6, 10, 'USD', 4.2, 50, $7, 'scraper')",
            country, days_ago, code, rank, asin, f"Item {asin}", f"https://amazon/dp/{asin}")


import pytest  # noqa: E402


@pytest.mark.parametrize("country", ["US", "IN"])
async def test_a_scraper_chart_is_compared_with_its_reading_a_week_older_in_both_markets(admin_conn, make_org, monkeypatch, country):
    monkeypatch.setattr(settings, "market", country)
    code = "bestsellers/pet-supplies"
    org_id = await make_org()
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE source = 'scraper' AND page_type = 'bestseller' AND query = $1 AND country = $2", code, country)
    try:
        await admin_conn.execute("UPDATE organizations SET industries = $1 WHERE id = $2", ["Pet Supplies"], org_id)
        await _scraper_chart(admin_conn, country, code, 8, ["B00000000A", "B00000000B"])  # a week before the one compared: ignored
        await _scraper_chart(admin_conn, country, code, 7, ["B00000000B", "B00000000C"])  # the newest reading 6+ days older: compared
        await _scraper_chart(admin_conn, country, code, 3, ["B00000000Z"])  # too recent to compare with
        await _scraper_chart(admin_conn, country, code, 1, ["B00000000C", "B00000000D"])
        [chart] = [c for c in await _charts_seen_by(org_id) if c.list_key == code]
        assert (chart.industry, chart.label, (chart.captured_on - chart.previous_on).days) == ("Pet Supplies", "Pet Supplies", 6)
        moved = {i.asin: (i.rank, i.previous_rank, i.change, i.new_on_chart) for i in chart.items}
        assert moved == {"B00000000C": (1, 2, 1, False), "B00000000D": (2, None, None, True)}
    finally:
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE source = 'scraper' AND page_type = 'bestseller' AND query = $1 AND country = $2", code, country)
