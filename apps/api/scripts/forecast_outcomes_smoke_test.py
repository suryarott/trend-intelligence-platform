"""End-to-end proof of Sprint 13's other deliverable
(docs/FORECASTING_ENGINE_PLAN.md): "once any org crosses the 8-12 week
threshold, begin writing forecast_outcomes rows... the org's
data-sufficiency status becomes queryable." Exercises both sides:

  - an org with >8 weeks of sales_history and a week-old product-level
    DemandSignal -> gets a forecast_outcomes row with the real summed
    actual_units_sold for that signal's outcome window, and re-running
    the job is idempotent (no duplicate row).
  - a sibling org with only a few days of history -> sufficient=False,
    nothing written for it — the threshold gate actually gates.

Seeds sales_history and product_demand_signals directly via the admin
DSN (same "direct SQL for state nothing else produces easily" pattern
scripts/demand_signal_smoke_test.py already uses for its Trend) rather
than driving 8+ weeks of real CSV uploads through the API.

Run inside the compose stack:

    docker compose exec api python -m scripts.forecast_outcomes_smoke_test
"""

import asyncio
import uuid
from datetime import date, timedelta

import asyncpg
from celery import Celery

from app.config import settings

_FORECASTING_BROKER = "redis://redis:6379/2"
_dispatch_app = Celery("forecast_outcomes_smoke_test", broker=_FORECASTING_BROKER, backend=_FORECASTING_BROKER)

SUFFICIENT_ORG_NAME = "Forecast Outcomes Sufficient Org"
INSUFFICIENT_ORG_NAME = "Forecast Outcomes Insufficient Org"


async def main() -> None:
    # A plain dict, not local variables _run() returns — an assertion
    # failure partway through _run() raises before any `return` executes,
    # which would otherwise leave main()'s own org-id variables at their
    # pre-try placeholder values and skip cleanup entirely (the exact
    # Sprint 11 lesson this try/finally exists to avoid). _run() populates
    # this holder as soon as each org is actually created, independent of
    # whether it later raises.
    created: dict = {}
    try:
        await _run(created)
    finally:
        await _cleanup(created.get("sufficient_org_id"), created.get("insufficient_org_id"))


async def _run(created: dict) -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        sufficient_org_id = await conn.fetchval(
            "INSERT INTO organizations (name) VALUES ($1) RETURNING id", SUFFICIENT_ORG_NAME
        )
        created["sufficient_org_id"] = sufficient_org_id
        insufficient_org_id = await conn.fetchval(
            "INSERT INTO organizations (name) VALUES ($1) RETURNING id", INSUFFICIENT_ORG_NAME
        )
        created["insufficient_org_id"] = insufficient_org_id
        product_id = await conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source) VALUES ($1, 'Demo Bottle', 'FO-BOTTLE', 'manual') RETURNING id",
            sufficient_org_id,
        )

        # 10 weeks of daily sales for the sufficient org (well past the
        # 8-week MINIMUM_WEEKS_FOR_OUTCOME_TRACKING threshold).
        start = date.today() - timedelta(weeks=10)
        for offset in range(70):
            await conn.execute(
                "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source) "
                "VALUES ($1, $2, 'FO-BOTTLE', $3, 5, 'csv_upload')",
                sufficient_org_id, product_id, start + timedelta(days=offset),
            )
        # Only 5 days of history for the sibling org.
        for offset in range(5):
            await conn.execute(
                "INSERT INTO sales_history (organization_id, sku, sale_date, units_sold, source) "
                "VALUES ($1, 'FO-OTHER', $2, 2, 'csv_upload')",
                insufficient_org_id, date.today() - timedelta(days=offset),
            )

        # A product-level DemandSignal computed 8 days ago — its 7-day
        # outcome window has already finished, so this run should score it.
        signal_id = await conn.fetchval(
            "INSERT INTO product_demand_signals (product_id, organization_id, demand_signal, signal_level, forecast_rules_version, computed_at) "
            "VALUES ($1, $2, 72.5, 'product', 'v1', now() - interval '8 days') RETURNING id",
            product_id, sufficient_org_id,
        )
    finally:
        await conn.close()
    print("PASS: seeded a sufficient org (10 weeks of sales + a week-old signal) and an insufficient sibling org")

    # --- trigger the job (same dispatch pattern as demand_signal_smoke_test.py) ---
    result = _dispatch_app.send_task("app.tasks.run_forecast_outcomes")
    task_result = result.get(timeout=30)
    print(f"PASS: run_forecast_outcomes completed: {task_result}")

    assert task_result["results"][str(sufficient_org_id)]["sufficient"] is True, (
        f"FAIL: expected the 10-week org to be flagged sufficient, got {task_result['results'].get(str(sufficient_org_id))}"
    )
    assert task_result["results"][str(insufficient_org_id)]["sufficient"] is False, (
        f"FAIL: expected the 5-day org to be flagged insufficient, got {task_result['results'].get(str(insufficient_org_id))}"
    )
    print("PASS: data-sufficiency threshold correctly gates on weeks of history, per org")

    conn = await asyncpg.connect(admin_dsn)
    try:
        outcome = await conn.fetchrow(
            "SELECT predicted_signal, actual_units_sold, period_start, period_end FROM forecast_outcomes WHERE product_demand_signal_id = $1",
            signal_id,
        )
        assert outcome is not None, "FAIL: no forecast_outcomes row written for the sufficient org's signal"
        assert float(outcome["predicted_signal"]) == 72.5, f"FAIL: {dict(outcome)}"
        # 8 days of the 7-day outcome window fall within our 10-week seed
        # range at 5 units/day -> 8 rows *inclusive* of period_end land in
        # [period_start, period_end], i.e. up to 8 days * 5 units.
        assert outcome["actual_units_sold"] > 0, f"FAIL: expected a real non-zero summed total, got {dict(outcome)}"
        print(f"PASS: forecast_outcomes row has the real summed actual demand: {dict(outcome)}")

        insufficient_rows = await conn.fetchval(
            "SELECT count(*) FROM forecast_outcomes WHERE organization_id = $1", insufficient_org_id
        )
        assert insufficient_rows == 0, f"FAIL: expected zero forecast_outcomes rows for the insufficient org, got {insufficient_rows}"
        print("PASS: insufficient org got no forecast_outcomes rows at all")
    finally:
        await conn.close()

    # --- idempotency: re-running must not duplicate the outcome row ---
    result2 = _dispatch_app.send_task("app.tasks.run_forecast_outcomes")
    task_result2 = result2.get(timeout=30)
    assert task_result2["results"][str(sufficient_org_id)]["outcomes_written"] == 0, (
        f"FAIL: expected 0 newly-written outcomes on a re-run (already logged), got {task_result2['results'][str(sufficient_org_id)]}"
    )
    conn = await asyncpg.connect(admin_dsn)
    try:
        count = await conn.fetchval("SELECT count(*) FROM forecast_outcomes WHERE product_demand_signal_id = $1", signal_id)
        assert count == 1, f"FAIL: expected exactly 1 forecast_outcomes row after re-running, got {count}"
    finally:
        await conn.close()
    print("PASS: re-running the job is idempotent — no duplicate forecast_outcomes row")

    print("\nAll forecast-outcomes (Sprint 13) smoke tests passed.")


async def _cleanup(sufficient_org_id, insufficient_org_id) -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        for org_id in (sufficient_org_id, insufficient_org_id):
            if org_id is None:
                continue
            await conn.execute("DELETE FROM forecast_outcomes WHERE organization_id = $1", org_id)
            await conn.execute("DELETE FROM product_demand_signals WHERE organization_id = $1", org_id)
            await conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
            await conn.execute("DELETE FROM products WHERE organization_id = $1", org_id)
            await conn.execute("DELETE FROM organizations WHERE id = $1", org_id)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
