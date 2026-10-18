"""Switching the server's market (settings.market, US -> IN): the trends built from the previous market's data are retired and
leave every client's screen, a trend with a signal since the switch stays, and a dry run writes nothing. New clients get the
market's country and currency, and Amazon links go to the market's site."""

import uuid
from datetime import datetime, timedelta, timezone

from app import bestsellers
from app.pricing_markets import MARKETS
from app.tasks import trend_cleanup


async def _scene(admin_conn, make_org, make_trend):
    tag = f"ms{uuid.uuid4().hex[:8]}"
    org_id = await make_org()
    product = await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Mat', 'manual', 'active') RETURNING id", org_id)
    old = await make_trend(f"{tag} old", status="validated", signal_count=1)
    new = await make_trend(f"{tag} new", status="validated", signal_count=1)
    for i, (trend_id, age) in enumerate(((old, timedelta(days=2)), (new, timedelta(0)))):
        await admin_conn.execute(
            "INSERT INTO raw_signals (source, external_id, raw_text, language, trend_id, ingested_at) VALUES ('google_trends', $1, 'yoga mat', 'en', $2, now() - $3::interval)",
            f"{tag}-{i}", trend_id, age)
    score = await admin_conn.fetchval(
        "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, scoring_rules_version, computed_at) "
        "VALUES ($1, $2, 60, 70, 65, 'v1', now()) RETURNING id", old, org_id)
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) VALUES ($1, $2, $3, 0.8, 0.8, 0, 1)",
        old, product, org_id)
    opportunity = await admin_conn.fetchval(
        "INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action, status) VALUES ($1, $2, $3, 'TEST', 'active') RETURNING id", score, org_id, old)
    return tag, old, new, opportunity


async def _cleanup(admin_conn, tag):
    await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")


async def test_a_dry_run_lists_the_old_markets_trends_and_writes_nothing(admin_conn, make_org, make_trend):
    tag, old, new, _ = await _scene(admin_conn, make_org, make_trend)
    try:
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        result = await trend_cleanup.retire_previous_market_trends(apply=False, since=since)
        assert f"{tag} old" in result["trends"] and f"{tag} new" not in result["trends"]
        assert await admin_conn.fetchval("SELECT status FROM trends WHERE id = $1", old) == "validated"
    finally:
        await _cleanup(admin_conn, tag)


async def test_applied_the_old_trends_retire_and_leave_the_clients_screens(admin_conn, make_org, make_trend):
    tag, old, new, opportunity = await _scene(admin_conn, make_org, make_trend)
    try:
        since = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        result = await trend_cleanup.retire_previous_market_trends(apply=True, since=since)
        assert await admin_conn.fetchval("SELECT status FROM trends WHERE id = $1", old) == "merged"
        assert "switch" in (await admin_conn.fetchval("SELECT attributes->>'retired' FROM trends WHERE id = $1", old))
        assert await admin_conn.fetchval("SELECT status FROM trends WHERE id = $1", new) == "validated"
        assert await admin_conn.fetchval("SELECT count(*) FROM trend_product_mapping WHERE trend_id = $1", old) == 0
        assert await admin_conn.fetchval("SELECT status FROM opportunities WHERE id = $1", opportunity) != "active"
        assert await admin_conn.fetchval("SELECT trend_id FROM raw_signals WHERE external_id = $1", f"{tag}-0") == old  # never regrouped
        assert result["mappings_removed"] >= 1
    finally:
        await _cleanup(admin_conn, tag)


def test_amazon_links_and_the_snapshot_marketplace_follow_the_market(monkeypatch):
    monkeypatch.setattr(bestsellers, "HOME", MARKETS["IN"])
    assert bestsellers.amazon_url("B0TEST1234") == "https://www.amazon.in/dp/B0TEST1234"
    assert MARKETS["IN"].currency == "INR" and MARKETS["IN"].location_code == 2356
