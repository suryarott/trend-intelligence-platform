"""The platform's outcome report (app/routers/admin_outcomes.py) through the real app_admin role: pooled over every client,
per client, and split by forecast-code version and scoring-rules version. Also proves migration 0057's SELECT grants."""

import uuid
from datetime import date, timedelta

import httpx

from app.auth.session import issue_app_token
from app.routers.admin_outcomes import compute_outcomes

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())


async def seed_org(admin_conn, make_org, name, forecast_errors, verdicts, engine="df-1", rules="v3"):
    """An organization with one product, scored forecast weeks (forecast 100 vs actual 100 +/- error) and scored recommendations."""
    org = await make_org()
    await admin_conn.execute("UPDATE organizations SET name = $2 WHERE id = $1", org, name)
    pid = await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'P', 'manual', 'active') RETURNING id", org)
    for i, error in enumerate(forecast_errors):
        week = THIS_MONDAY - timedelta(weeks=i + 2)
        await admin_conn.execute(
            "INSERT INTO forecast_week_outcomes (organization_id, product_id, made_on, week_start, weeks_ahead, method, basis, engine_version, forecast, low, high, naive, actual, abs_error, naive_abs_error, in_range, scored_on) "
            "VALUES ($1, $2, $3, $4, 1, 'trend', 'own', $5, 100, 80, 120, 90, $6, $7, $8, $9, $10)",
            org, pid, week - timedelta(days=7), week, engine, 100 + error, abs(error), abs(10 + error), abs(error) <= 20, TODAY)
    for i, verdict in enumerate(verdicts):
        snap = await admin_conn.fetchval(
            "INSERT INTO purchase_recommendation_snapshots (organization_id, product_id, snapshot_date, recommended_qty, risk_level, trend_driven, demand_uplift_multiplier, weekly_rate, rate_source, "
            "stock_at_decision, safety_stock_units, moq, horizon_days, scoring_rules_version) VALUES ($1, $2, $3, 100, 'OK', false, 1, 50, 'sales', 10, 10, 1, 30, $4) RETURNING id",
            org, pid, THIS_MONDAY - timedelta(weeks=20 + i), rules)
        await admin_conn.execute(
            "INSERT INTO purchase_recommendation_outcomes (organization_id, product_id, snapshot_id, window_start, window_end, units_sold, needed_units, recommended_qty, verdict, scored_on) "
            "VALUES ($1, $2, $3, $4, $5, 90, 100, 100, $6, $7)", org, pid, snap, THIS_MONDAY - timedelta(weeks=20 + i), THIS_MONDAY - timedelta(weeks=16 + i), verdict, TODAY)
    return org


async def test_the_report_pools_every_client_and_splits_by_engine_and_rules_version(admin_conn, admin_db, make_org):
    a = await seed_org(admin_conn, make_org, "Alpha Sports", [0, 10, -10, 30], ["right_sized", "right_sized", "too_much"], rules="v3")
    b = await seed_org(admin_conn, make_org, "Beta Gear", [5, 5], ["right_sized", "too_little"], engine="df-2", rules="v3.1")
    report = await compute_outcomes(admin_db, 26)
    mine = {o.organization_id: o for o in report.organizations}
    assert (mine[a].forecast_weeks_scored, mine[a].recommendations_scored) == (4, 3)
    assert mine[a].wmape == round((0 + 10 + 10 + 30) / (100 + 110 + 90 + 130), 4)
    assert mine[b].wmape == round(10 / 210, 4) and mine[b].pct_right == 0.5
    versions = {v["engine_version"]: v for v in report.by_engine_version}
    assert versions["df-1"]["scored"] >= 4 and versions["df-2"]["scored"] >= 2
    rules = {v["rules_version"]: v for v in report.by_rules_version}
    assert rules["v3"]["scored"] >= 3 and rules["v3.1"]["scored"] >= 2
    assert report.forecasts["scored_weeks"] >= 6 and report.recommendations["scored"] >= 5


async def test_an_organization_with_nothing_scored_is_listed_with_empty_figures(admin_conn, admin_db, make_org):
    org = await make_org()
    report = await compute_outcomes(admin_db, 26)
    row = next(o for o in report.organizations if o.organization_id == org)
    assert (row.forecast_weeks_scored, row.wmape, row.recommendations_scored, row.pct_right) == (0, None, 0, None)


async def test_only_platform_admins_can_read_the_report(admin_conn, make_org, asgi_app):
    org = await make_org()
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_admin'), $2) RETURNING id", org, f"{uuid.uuid4().hex[:8]}@test.invalid")
    token = issue_app_token(uid, org, "client_admin")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/admin/outcomes", headers={"Authorization": f"Bearer {token}"})).status_code == 403
