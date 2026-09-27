"""Regression tests for the bug where forecast_outcomes was never written:
demand_signal overwrote each prediction (resetting computed_at) 30 minutes
before outcomes ran, so every window looked unfinished. Fixed with
append-only demand_signal_snapshots (migration 0036)."""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.db import session, set_tenant
from app.jobs import demand_signal, forecast_outcomes


async def _snapshot(org, value, signal_id=None):
    """Write a snapshot through the real code path, as app_forecasting."""
    async with session() as db:
        await set_tenant(db, org["org_id"])
        await demand_signal._snapshot_signal(
            db, signal_id, org["product_id"], org["trend_id"], org["org_id"], value, 100.0, "v1",
        )
        await db.commit()


async def test_two_weekly_cycles_produce_two_outcomes(admin_conn, seeded_org):
    org = seeded_org
    # The live row, just overwritten this week — the state that used to block everything.
    signal_id = await admin_conn.fetchval(
        "INSERT INTO product_demand_signals (product_id, trend_id, organization_id, demand_signal, signal_level, "
        "forecast_rules_version) VALUES ($1, $2, $3, 72.5, 'product', 'v1') RETURNING id",
        org["product_id"], org["trend_id"], org["org_id"],
    )
    for days_ago, value in ((21, 60.0), (14, 65.0), (0, 72.5)):
        await admin_conn.execute(
            "INSERT INTO demand_signal_snapshots (organization_id, product_id, trend_id, product_demand_signal_id, "
            "demand_signal, forecast_rules_version, snapshot_date) VALUES ($1, $2, $3, $4, $5, 'v1', $6)",
            org["org_id"], org["product_id"], org["trend_id"], signal_id, value, date.today() - timedelta(days=days_ago),
        )

    result = await forecast_outcomes._compute_org(str(org["org_id"]))
    assert result["sufficient"] and result["outcomes_written"] == 2

    rows = await admin_conn.fetch(
        "SELECT predicted_signal, actual_units_sold, period_start, period_end FROM forecast_outcomes "
        "WHERE organization_id = $1 ORDER BY period_start",
        org["org_id"],
    )
    assert [float(r["predicted_signal"]) for r in rows] == [60.0, 65.0]
    for r in rows:
        assert (r["period_end"] - r["period_start"]).days == 6  # 7 days inclusive, not 8
        assert r["actual_units_sold"] == 35

    again = await forecast_outcomes._compute_org(str(org["org_id"]))
    assert again["outcomes_written"] == 0  # each snapshot scored once


async def test_window_waits_for_sales_to_settle(admin_conn, seeded_org):
    await _snapshot(seeded_org, 50.0)
    # Window ended yesterday (snapshot 7 days ago) — still inside the 2-day settle period.
    await admin_conn.execute(
        "UPDATE demand_signal_snapshots SET snapshot_date = current_date - 7 WHERE organization_id = $1",
        seeded_org["org_id"],
    )
    assert (await forecast_outcomes._compute_org(str(seeded_org["org_id"])))["outcomes_written"] == 0


async def test_snapshot_is_append_only_and_same_day_rerun_keeps_first(admin_conn, seeded_org):
    await _snapshot(seeded_org, 40.0)
    await _snapshot(seeded_org, 99.0)  # a same-day re-run
    values = await admin_conn.fetch(
        "SELECT demand_signal FROM demand_signal_snapshots WHERE organization_id = $1", seeded_org["org_id"]
    )
    assert [float(v["demand_signal"]) for v in values] == [40.0]

    # app_forecasting cannot rewrite history (INSERT+SELECT grant only).
    async with session() as db:
        await set_tenant(db, seeded_org["org_id"])
        with pytest.raises(Exception, match="permission denied"):
            await db.execute(text("UPDATE demand_signal_snapshots SET demand_signal = 1"))
