"""Marketplace momentum of a catalogue product, read back from the scraper's staged signals: matched by ASIN on the charts and in this
market's Amazon search, the newest reading per listing, the -1..+1 factor, and nothing for a product without an ASIN."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app import marketplace_momentum as mm

TODAY = date(2026, 11, 20)


def _mv(metric, value, day, listing="us:bestsellers/kitchen", source="scrape_amazon_charts"):
    return mm.Movement(metric=metric, value=value, rank=5, day=day, source=source, listing=listing, url=None)


def test_the_asin_is_looked_up_on_the_charts_and_in_this_markets_amazon_search():
    assert mm.signal_keys("B0ABC12345") == ["B0ABC12345", f"{mm.AMAZON_SITE}:B0ABC12345"]
    assert not mm.AMAZON_SITE.startswith("www.")


def test_a_staged_signal_becomes_a_movement_and_a_malformed_one_fails():
    row = SimpleNamespace(source="scrape_search", query="us:garlic press", url="https://x/dp/B0ABC12345", metrics={
        "metric": "rank_climb", "value": 14, "window": {"from": "2026-11-12", "to": "2026-11-19"},
        "inputs": [{"day": "2026-11-12", "rank": 20}, {"day": "2026-11-19", "rank": 6}]})
    mv = mm.to_movement(row)
    assert (mv.metric, mv.value, mv.rank, mv.day, mv.listing) == ("rank_climb", 14.0, 6, date(2026, 11, 19), "garlic press")
    with pytest.raises(KeyError):
        mm.to_movement(SimpleNamespace(source="scrape_search", query=None, url=None, metrics={"metric": "rank_climb"}))


def test_only_the_newest_reading_of_each_listing_and_metric_is_kept_newest_first():
    old, new = TODAY - timedelta(days=7), TODAY
    other = _mv("rank_climb", 3, old, listing="new-releases/kitchen")
    kept = mm.newest_per_listing([_mv("rank_climb", 2, old), _mv("rank_climb", 8, new), other, _mv("review_velocity", 1.5, old)])
    assert [(k.metric, k.value, k.listing) for k in kept] == [
        ("rank_climb", 8, "us:bestsellers/kitchen"), ("rank_climb", 3, "new-releases/kitchen"), ("review_velocity", 1.5, "us:bestsellers/kitchen")]


def test_the_factor_scales_climbs_counts_new_entries_in_full_and_ignores_reviews():
    assert mm.factor([]) == 0.0
    assert mm.factor([_mv("review_velocity", 40, TODAY)]) == 0.0  # no baseline to judge a review rate against: not scored
    assert mm.factor([_mv("rank_climb", 5, TODAY)]) == 0.5
    assert mm.factor([_mv("rank_climb", 30, TODAY)]) == 1.0 and mm.factor([_mv("rank_climb", -30, TODAY)]) == -1.0
    assert mm.factor([_mv("new_on_chart", 7, TODAY, listing="a"), _mv("rank_climb", -5, TODAY, listing="b")]) == 0.25
    # One listing: its newest rank movement decides, whichever metric it is.
    assert mm.factor([_mv("new_on_chart", 7, TODAY - timedelta(days=7)), _mv("rank_climb", -2, TODAY)]) == -0.2


async def test_a_product_without_an_asin_has_no_momentum():
    out = await mm.product_momentum(None, SimpleNamespace(external_id="gid://shopify/1", sku="MAT-1"), today=TODAY)
    assert (out.asin, out.movements, out.factor) == (None, [], 0.0)


async def _signal(admin_conn, *, source, entity_id, metric, value, day, query, rank=None):
    metrics = {"metric": metric, "value": value, "unit": "x", "window": {"from": (day - timedelta(days=7)).isoformat(), "to": day.isoformat()},
               "inputs": [{"day": day.isoformat(), "rank": rank}], "entity_type": "chart_entry", "entity_id": entity_id}
    observed = datetime.combine(day + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, query, url, metrics, observed_at) VALUES ($1, $2, 'x', $3, 'https://x', $4::jsonb, $5)",
        source, f"signal:{metric}:chart_entry:{entity_id}:{query}:{day}", query, json.dumps(metrics), observed)


async def test_a_products_signals_are_read_by_its_asin_within_the_window(admin_conn):
    from app.db import fresh_worker_session

    tag = uuid.uuid4().hex[:6].upper()
    asin, other = f"B0M{tag}X", f"B0O{tag}X"
    try:
        await _signal(admin_conn, source="scrape_amazon_charts", entity_id=asin, metric="rank_climb", value=12, day=TODAY - timedelta(days=1),
                      query="us:bestsellers/kitchen", rank=4)
        await _signal(admin_conn, source="scrape_search", entity_id=f"{mm.AMAZON_SITE}:{asin}", metric="new_on_chart", value=6, day=TODAY,
                      query="us:garlic press", rank=6)
        await _signal(admin_conn, source="scrape_search", entity_id=f"{mm.AMAZON_SITE}:{asin}", metric="review_velocity", value=2.5,
                      day=TODAY, query="us:garlic press", rank=6)
        await _signal(admin_conn, source="scrape_amazon_charts", entity_id=asin, metric="rank_climb", value=-40, day=TODAY - timedelta(days=30),
                      query="us:bestsellers/home", rank=44)  # outside the window
        await _signal(admin_conn, source="scrape_amazon_charts", entity_id=asin, metric="price_change_pct", value=-15, day=TODAY,
                      query="us:bestsellers/kitchen")  # not a momentum metric
        await _signal(admin_conn, source="scrape_amazon_charts", entity_id=other, metric="rank_climb", value=50, day=TODAY,
                      query="us:bestsellers/kitchen", rank=1)  # someone else's listing
        async with fresh_worker_session() as db:
            out = await mm.product_momentum(db, SimpleNamespace(external_id=None, sku=asin.lower()), today=TODAY)
        assert out.asin == asin and out.window_days == mm.WINDOW_DAYS
        assert [(m.metric, m.listing, m.rank) for m in out.movements] == [
            ("new_on_chart", "garlic press", 6), ("review_velocity", "garlic press", 6), ("rank_climb", "bestsellers/kitchen", 4)]
        assert out.factor == 1.0  # (new entry 1.0 + 12 places capped at 1.0) / 2
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"signal:%{tag}%")


async def test_the_product_page_gets_its_own_products_momentum_and_404_for_another_orgs(admin_conn, make_org):
    from fastapi import HTTPException

    from app.auth.dependencies import CurrentUser
    from app.db import fresh_worker_session, set_tenant
    from app.routers import product_momentum as router

    mine, theirs = await make_org(), await make_org()
    asin = f"B0P{uuid.uuid4().hex[:6].upper()}X"
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, sku) VALUES ($1, 'Press', 'manual', 'active', $2) RETURNING id", mine, asin)

    async def get(org_id):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await router.get_marketplace_momentum(pid, CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin"), db)

    got = await get(mine)
    assert (got.asin, got.movements, got.factor) == (asin, [], 0.0)  # an ASIN, no signals yet
    with pytest.raises(HTTPException) as denied:
        await get(theirs)
    assert denied.value.status_code == 404


async def test_opportunity_moves_with_marketplace_momentum_only_when_the_rule_says_so(admin_conn, make_org, make_trend):
    from app.db import fresh_worker_session, set_tenant
    from app.models import Trend
    from app.tasks import opportunity as opportunity_task

    org_id, trend_id, tag = await make_org(), await make_trend("Press craze"), uuid.uuid4().hex[:6].upper()
    own, idea, today = f"B0W{tag}X", f"B0I{tag}X", date.today()
    for sku, source, status_, score in ((own, "manual", "active", 0.9), (idea, "industry_watch", "watchlist", 0.99)):  # the market idea matches the trend even better
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, source, status, sku) VALUES ($1, 'P', $2, $3, $4) RETURNING id", org_id, source, status_, sku)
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
        rule = {"marketplace_momentum_weight": 0.2}
        assert await score(rule) == pytest.approx(60.0)  # no signals: no data is not a falling product
        await _signal(admin_conn, source="scrape_amazon_charts", entity_id=idea, metric="rank_climb", value=-30, day=today,
                      query="us:bestsellers/kitchen", rank=40)
        assert await score(rule) == pytest.approx(48.0)  # only the idea moved: it decides, x0.8
        await _signal(admin_conn, source="scrape_search", entity_id=f"{mm.AMAZON_SITE}:{own}", metric="new_on_chart", value=4, day=today,
                      query="us:garlic press", rank=4)
        assert await score(rule) == pytest.approx(72.0)  # the client's own product leads: x1.2
        assert await score() == pytest.approx(60.0)  # a rule version without the parameter: unchanged
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"signal:%{tag}%")
