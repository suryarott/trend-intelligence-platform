"""Pilot activity: what each client did, counted from the records their actions already leave (no click tracking), because the
opportunity targets cannot be measured while the market has no opportunities above IGNORE."""

import json
import uuid

import httpx

from app.routers.admin_pilot_metrics import compute_pilot_activity
from tests.test_switches import user_token


async def product(admin_conn, org, name, status="active"):
    return await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, 'manual', $3, $4::jsonb) RETURNING id",
        org, name, status, json.dumps({"search_query": [name.lower()]}))


async def follow(admin_conn, org, pid, *, days_ago, status="active"):
    await admin_conn.execute(
        "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency, status, created_at) "
        "VALUES ($1, $2, $3, 2840, 'en', 'USD', $4, now() - make_interval(days => $5))", pid, org, f"kw {uuid.uuid4().hex[:6]}", status, days_ago)


async def price_event(admin_conn, org, pid, kind, *, created_days_ago, acknowledged_days_ago=None):
    await admin_conn.execute(
        "INSERT INTO price_events (organization_id, product_id, kind, reading_id, headline, created_at, acknowledged_at) "
        "VALUES ($1, $2, $3, $4, 'h', now() - make_interval(days => $5), CASE WHEN $6::int IS NULL THEN NULL ELSE now() - make_interval(days => $6::int) END)",
        org, pid, kind, uuid.uuid4(), created_days_ago, acknowledged_days_ago)


async def seed_busy_client(admin_conn, make_org):
    org = await make_org("Busy Brand")
    await admin_conn.execute("UPDATE organizations SET created_at = now() - interval '3 days' WHERE id = $1", org)
    a = await product(admin_conn, org, "Alpha")
    b = await product(admin_conn, org, "Beta")
    c = await product(admin_conn, org, "Gamma")
    await product(admin_conn, org, "Wishlist", status="watchlist")  # market watchlist ideas are not their products
    await follow(admin_conn, org, a, days_ago=30)  # followed long ago: counts as followed, not as something done this fortnight
    await follow(admin_conn, org, b, days_ago=1)
    await follow(admin_conn, org, c, days_ago=1, status="paused")  # followed then stopped: a thing they did, not a price still followed
    await price_event(admin_conn, org, b, "undercut", created_days_ago=2, acknowledged_days_ago=1)
    await price_event(admin_conn, org, b, "market_moved", created_days_ago=2)
    await price_event(admin_conn, org, a, "market_lost", created_days_ago=40, acknowledged_days_ago=39)  # outside the window
    await admin_conn.execute(
        "INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline, created_at, acknowledged_at) "
        "VALUES ($1, $2, 'sales_surge', current_date - 3, 'h', now() - interval '3 days', now() - interval '2 days')", org, a)
    await admin_conn.execute(
        "INSERT INTO purchase_overrides (organization_id, product_id, recommended_qty, override_qty, reason, stock_at_decision, safety_stock_units, horizon_days) "
        "VALUES ($1, $2, 50, 80, 'promo coming', 10, 5, 30)", org, a)
    await admin_conn.execute(
        "INSERT INTO research_reports (organization_id, cache_key, keywords, location, time_range, report, created_at) VALUES ($1, 'k', jsonb_build_array('yoga mat'), 'US', '12m', '{}'::jsonb, now() - interval '5 days')", org)
    # a first analysis that finished 13 minutes after the client was created, a failed one, and a later one
    await admin_conn.execute(
        "INSERT INTO onboarding_runs (organization_id, trigger, status, budget_usd, spent_usd, created_at, finished_at) "
        "VALUES ($1, 'catalog_upload', 'completed', 3, 0.2, now() - interval '3 days' + interval '1 minute', now() - interval '3 days' + interval '13 minutes')", org)
    # an earlier run that FAILED two minutes in: it has a finish time but it is not a finished analysis
    await admin_conn.execute(
        "INSERT INTO onboarding_runs (organization_id, trigger, status, budget_usd, spent_usd, created_at, finished_at) "
        "VALUES ($1, 'manual', 'failed', 3, 0, now() - interval '3 days' + interval '30 seconds', now() - interval '3 days' + interval '2 minutes')", org)
    await admin_conn.execute(
        "INSERT INTO onboarding_runs (organization_id, trigger, status, budget_usd, spent_usd, created_at, finished_at) "
        "VALUES ($1, 'manual', 'completed', 3, 0.1, now() - interval '12 hours', now() - interval '11 hours')", org)
    return org


async def test_each_client_is_counted_from_the_records_of_what_they_did(admin_conn, admin_db, make_org):
    busy = await seed_busy_client(admin_conn, make_org)
    quiet = await make_org("Quiet Brand")
    out = await compute_pilot_activity(admin_db, 14)
    by_name = {r.organization_name: r for r in out.organizations}
    assert "Platform Operations" not in by_name and out.window_days == 14  # the platform's own organization is not a client
    r = by_name["Busy Brand"]
    assert r.organization_id == busy and r.products == 3  # the watchlist idea is not a product of theirs
    assert r.first_value_minutes == 13.0  # created to first finished analysis, not to the later one
    assert (r.analysis_runs, r.followed_prices, r.price_changes, r.demand_signals) == (3, 2, 2, 1)  # the 40-day-old change is outside; the paused product is not followed
    # 2 products followed in the window (one since stopped) + 1 price change and 1 demand signal acknowledged + 1 override + 1 research report
    assert r.actions == 6
    assert r.last_activity_at is not None and (r.last_activity_at - out.organizations[0].joined_at).total_seconds() > 0
    q = by_name["Quiet Brand"]
    assert q.organization_id == quiet
    assert (q.products, q.first_value_minutes, q.analysis_runs, q.followed_prices, q.actions, q.last_activity_at) == (0, None, 0, 0, 0, None)


async def test_a_shorter_window_leaves_out_what_happened_before_it_but_not_what_they_still_follow(admin_conn, admin_db, make_org):
    await seed_busy_client(admin_conn, make_org)
    r = next(x for x in (await compute_pilot_activity(admin_db, 4)).organizations if x.organization_name == "Busy Brand")
    assert r.actions == 5 and r.followed_prices == 2  # the research report from 5 days ago is out; follows are about now
    r = next(x for x in (await compute_pilot_activity(admin_db, 1)).organizations if x.organization_name == "Busy Brand")
    assert r.actions == 1  # only the buy-list override from just now (a day ago is not inside 1 day: the follows were 1 day + a little ago)
    assert r.analysis_runs == 1  # the run from 12 hours ago


async def test_only_platform_admins_can_read_it_over_http(admin_conn, make_org, asgi_app):
    org = await make_org()
    _, admin = await user_token(admin_conn, org, "platform_admin")
    _, client_user = await user_token(admin_conn, org, "client_admin")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/admin/pilot-metrics/activity", headers={"Authorization": f"Bearer {client_user}"})).status_code == 403
        reply = await client.get("/admin/pilot-metrics/activity?days=14", headers={"Authorization": f"Bearer {admin}"})
        assert reply.status_code == 200 and reply.json()["window_days"] == 14
        assert (await client.get("/admin/pilot-metrics/activity?days=0", headers={"Authorization": f"Bearer {admin}"})).status_code == 422


def test_the_interactive_docs_are_closed_in_production_and_open_elsewhere():
    """The docs and the schema list every route; production does not serve them. Imported in a fresh interpreter so the setting is read at start-up."""
    import subprocess
    import sys

    code = (
        "from fastapi.testclient import TestClient\n"
        "from app.main import app\n"
        "c = TestClient(app)\n"
        "print(sorted((p, c.get(p).status_code) for p in ('/docs', '/redoc', '/openapi.json')))\n"
    )
    import os
    for environment, expected in (("production", 404), ("local", 200)):
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "ENVIRONMENT": environment, "APP_JWT_SECRET": "test-" + "x" * 60}, timeout=120)  # production refuses the default secret
        assert out.returncode == 0, out.stderr[-600:]
        assert out.stdout.strip() == str(sorted((p, expected) for p in ("/docs", "/redoc", "/openapi.json"))), (environment, out.stdout)
