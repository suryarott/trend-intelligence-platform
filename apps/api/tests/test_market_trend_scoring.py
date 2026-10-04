"""Google Trends market-trend score in scoring: which reading belongs to a
product, how it moves opportunity ranking and restock size, and that rule
versions without the parameters (v3) behave exactly as before."""

import json
import uuid
from types import SimpleNamespace

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.market_trend import opportunity_factor, readings_for, restock_multiplier, search_keyword
from app.models import Product, Trend
from app.routers import products as products_router
from app.tasks import opportunity as opportunity_task
from app.tasks import purchase_recommendation as pr_task

MT = {"weight": 0.5, "min_multiplier": 0.8, "max_multiplier": 1.5, "max_age_days": 21}


def test_a_product_is_looked_up_by_its_search_phrase_else_its_name():
    assert search_keyword(Product(name="Nylon USB-C Cable (6ft)", attributes={"search_query": ["USB C  cable"]})) == "usb c cable"
    assert search_keyword(Product(name="  Ceramic   Dripper ", attributes=None)) == "ceramic dripper"
    assert search_keyword(Product(name="Dripper", attributes={"search_query": []})) == "dripper"


def test_score_to_factor_and_restock_multiplier():
    assert [opportunity_factor(s) for s in (0, 25, 50, 75, 100)] == [-1, -0.5, 0, 0.5, 1]
    assert restock_multiplier(50, MT) == 1.0
    assert restock_multiplier(100, MT) == 1.5 and restock_multiplier(75, MT) == 1.25
    assert restock_multiplier(0, MT) == 0.8  # 1 - 0.5 would be 0.5: held at the rule's floor
    assert restock_multiplier(100, {**MT, "weight": 2.0}) == 1.5  # clamped to the cap


async def _reading(admin_conn, keyword, score, status="ok", days_old=0):
    await admin_conn.execute(
        "INSERT INTO keyword_market_trends (keyword, status, source, score, direction, metrics, series, fetched_at) "
        "VALUES ($1, $2, 'dataforseo', $3, 'rising', '{}'::jsonb, '[[\"2026-09-27\", 50]]'::jsonb, now() - make_interval(days => $4)) "
        "ON CONFLICT (keyword) DO UPDATE SET status = $2, score = $3, fetched_at = now() - make_interval(days => $4)",
        keyword, status, score, days_old)


async def test_only_ok_scored_fresh_readings_are_used(admin_conn):
    tag = uuid.uuid4().hex[:6]
    good, stale, failed, nodata, broader = (f"{n}-{tag}" for n in ("good", "stale", "failed", "nodata", "broader"))
    try:
        await _reading(admin_conn, good, 70)
        await _reading(admin_conn, stale, 70, days_old=40)
        await _reading(admin_conn, failed, None, status="failed")
        await _reading(admin_conn, nodata, None, status="no_data")
        await _reading(admin_conn, broader, 70, status="broader")  # a wider search's curve: shown on the card, never scored
        async with fresh_worker_session() as db:
            found = await readings_for(db, [good, stale, failed, nodata, broader, "unknown"])
        assert set(found) == {good}
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword LIKE $1", f"%-{tag}")


async def test_opportunity_moves_with_the_markets_search_interest_only_when_the_rule_says_so(admin_conn, make_org, make_trend):
    org_id, trend_id, tag = await make_org(), await make_trend("Cable craze"), uuid.uuid4().hex[:6]
    own, idea = f"usb c cable {tag}", f"phone charger {tag}"
    own_id = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Cable', 'manual', 'active', $2::jsonb) RETURNING id",
        org_id, json.dumps({"search_query": [own]}))
    idea_id = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Charger', 'industry_watch', 'watchlist', $2::jsonb) RETURNING id",
        org_id, json.dumps({"search_query": [idea]}))
    for pid, score in ((own_id, 0.9), (idea_id, 0.99)):  # the market idea matches the trend even better
        await admin_conn.execute(
            "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
            "VALUES ($1, $2, $3, $4, $4, 0, 1)", trend_id, pid, org_id, score)
    params = {"timing_multiplier": {}, "commercial_potential_weight": 0.10, "saturation_penalty_weight": 0.20}
    row = SimpleNamespace(trend_strength=60.0, client_relevance=60.0, organization_id=org_id)

    async def score(extra=None):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await opportunity_task._compute_opportunity(db, await db.get(Trend, trend_id), row, {**params, **(extra or {})})

    try:
        rule = {"market_trend_weight": 0.2}
        assert await score(rule) == pytest.approx(60.0)  # no reading yet: no data is not a falling market
        await _reading(admin_conn, own, 100)
        await _reading(admin_conn, idea, 0)  # the idea's market is collapsing, but the client's own product leads
        assert await score(rule) == pytest.approx(72.0)  # x1.2
        assert await score() == pytest.approx(60.0)  # v3 (no parameter): unchanged
        await _reading(admin_conn, own, 0)
        assert await score(rule) == pytest.approx(48.0)  # x0.8
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = ANY($1)", [own, idea])


async def test_restock_uplift_follows_the_products_own_search_interest(admin_conn, make_org):
    org_id, tag = await make_org(), uuid.uuid4().hex[:6]
    keyword = f"pour over dripper {tag}"
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Dripper', 'manual', 'active', $2::jsonb) RETURNING id",
        org_id, json.dumps({"search_query": [keyword]}))
    await admin_conn.execute(
        "INSERT INTO product_inventory (organization_id, product_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq) "
        "VALUES ($1, $2, 100, 50, 14, 14, 10)", org_id, pid)  # no trend mapped: a routine row
    base = {"band_uplift": {"80": 1.5, "55": 1.3, "30": 1.1, "default": 1.0}, "lifecycle_adjustment": {},
            "trend_window_weeks": 8, "trend_driven_threshold": 1.15}

    async def run(extra):
        await pr_task._compute_org(str(org_id), "test", {"purchase_recommendation": {**base, **extra}}, None)
        return await admin_conn.fetchrow(
            "SELECT demand_uplift_multiplier, recommended_qty, trend_driven FROM purchase_recommendations WHERE product_id = $1", pid)

    try:
        plain = await run({})
        assert (plain["demand_uplift_multiplier"], plain["recommended_qty"]) == (1.0, 400)  # 8 x 50 + 100 safety - 100 stock
        await _reading(admin_conn, keyword, 100)
        assert (await run({}))["demand_uplift_multiplier"] == 1.0  # v3-style rules ignore the reading
        rising = await run({"market_trend": MT})
        assert rising["demand_uplift_multiplier"] == 1.5 and rising["recommended_qty"] == 600 and rising["trend_driven"]
        await _reading(admin_conn, keyword, 0)
        falling = await run({"market_trend": MT})  # a falling market never cuts below the baseline
        assert falling["demand_uplift_multiplier"] == 1.0 and falling["recommended_qty"] == 400
        await _reading(admin_conn, keyword, 100, days_old=40)
        assert (await run({"market_trend": MT}))["demand_uplift_multiplier"] == 1.0  # stale reading: ignored
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)


async def test_product_page_gets_the_reading_or_nothing(admin_conn, make_org):
    org_id, tag = await make_org(), uuid.uuid4().hex[:6]
    keyword = f"yoga mat {tag}"
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Mat', 'manual', 'active', $2::jsonb) RETURNING id",
        org_id, json.dumps({"search_query": [keyword]}))
    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")

    async def get():
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await products_router.get_product_market_trend(pid, user, db)

    try:
        assert await get() is None
        await _reading(admin_conn, keyword, 64)
        got = await get()
        assert (got.keyword, got.status, got.score, got.direction, got.source) == (keyword, "ok", 64.0, "rising", "dataforseo")
        assert got.series == [["2026-09-27", 50]]

        # too little data for the exact phrase: the card gets the wider search's curve and which one it was
        await admin_conn.execute(
            "UPDATE keyword_market_trends SET status = 'broader', metrics = '{\"read_as\": \"mat\"}'::jsonb WHERE keyword = $1", keyword)
        got = await get()
        assert (got.keyword, got.status, got.metrics["read_as"], got.score) == (keyword, "broader", "mat", 64.0)
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)
