"""A suspended client costs nothing: the paid search and forecasting jobs skip it,
and pick it up again the moment it is reactivated."""

import json
import uuid

from app.jobs.market_trend_refresh import _wanted_keywords


async def test_suspended_organizations_are_left_out_of_the_weekly_google_trends_refresh(admin_conn):
    tag = uuid.uuid4().hex[:6]
    live_kw, paused_kw = f"livezz item {tag}", f"pausedzz item {tag}"
    orgs = {}
    for name, kw in (("live", live_kw), ("paused", paused_kw)):
        orgs[name] = await admin_conn.fetchval("INSERT INTO organizations (name) VALUES ($1) RETURNING id", f"susp-test-{name}-{tag}")
        await admin_conn.execute(
            "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Item', 'manual', 'active', $2::jsonb)",
            orgs[name], json.dumps({"search_query": [kw]}))
    try:
        await admin_conn.execute("UPDATE organizations SET status = 'suspended' WHERE id = $1", orgs["paused"])
        wanted = await _wanted_keywords()
        assert live_kw in wanted and paused_kw not in wanted

        await admin_conn.execute("UPDATE organizations SET status = 'active' WHERE id = $1", orgs["paused"])
        assert paused_kw in await _wanted_keywords()  # reactivated: back in the next run
    finally:
        for org in orgs.values():
            await admin_conn.execute("DELETE FROM products WHERE organization_id = $1", org)
            await admin_conn.execute("DELETE FROM organizations WHERE id = $1", org)
