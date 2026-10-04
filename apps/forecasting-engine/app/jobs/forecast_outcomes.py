"""Data-sufficiency tracking + forecast_outcomes writer
(docs/FORECASTING_ENGINE_PLAN.md Sprint 13): "once any org crosses the
8-12 week threshold, begin writing forecast_outcomes rows (predicted
signal vs. actual demand) — laying groundwork for Phase 2, not training
anything yet."

An org's "data-sufficiency status becomes queryable" (Sprint 13's
acceptance criteria) via this job's own task result for now — a real
admin-facing screen/endpoint for it is Sprint 14's explicit deliverable,
not this one's; building that here would be scope creep ahead of the
sprint that actually owns it.

Runs per-org, same RLS reasoning as jobs/demand_signal.py: sales_history
and product_demand_signals are both tenant-scoped, app_forecasting has no
BYPASSRLS, so every read/write below runs inside a set_tenant()-scoped
transaction.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta

from sqlalchemy import func, select

from app.db import active_organizations, demand_signal_snapshots, forecast_outcomes, organizations, sales_history, session, set_tenant
from app.jobs import track_job

# §3.2's own threshold — "8-12 weeks of sales history" is the minimum the
# plan doc (and the research it cites) calls reliable at all. [ASSUMPTION],
# same caveat every other scoring/threshold constant in this codebase
# carries — §6 of the plan doc flags the exact number as still open;
# starting at the low end of the doc's own 8-12 week range rather than
# guessing a fresh one.
MINIMUM_WEEKS_FOR_OUTCOME_TRACKING = 8

# How far forward from a prediction its "actual demand" is measured — the
# 7 days starting on the snapshot date (inclusive bounds, so the window
# ends on day 6; an earlier version used start + 7 with inclusive bounds
# and silently measured 8 days). Matches the weekly cadence both this job
# and demand_signal.py run on.
OUTCOME_WINDOW_DAYS = 7

# Sales for the last day of a window can land late (a CSV uploaded the
# next morning, Shopify's 6-hourly sync), and an outcome row is written
# once and never revised — so a window is only scored once this many full
# days have passed after it ends. With both jobs on Monday, a prediction
# is scored two weeks after it was made.
SALES_SETTLE_DAYS = 2


async def _weeks_of_history(db, organization_id: uuid.UUID) -> float:
    row = (
        await db.execute(
            select(func.min(sales_history.c.sale_date), func.max(sales_history.c.sale_date)).where(
                sales_history.c.organization_id == organization_id
            )
        )
    ).first()
    if row is None or row[0] is None or row[1] is None:
        return 0.0
    return (row[1] - row[0]).days / 7


async def _actual_units_sold(db, organization_id: uuid.UUID, product_id: uuid.UUID, period_start: date, period_end: date) -> int:
    total = await db.scalar(
        select(func.coalesce(func.sum(sales_history.c.units_sold), 0)).where(
            sales_history.c.organization_id == organization_id,
            sales_history.c.product_id == product_id,
            sales_history.c.sale_date >= period_start,
            sales_history.c.sale_date <= period_end,
        )
    )
    return int(total or 0)


async def _compute_org(organization_id: str) -> dict:
    org_uuid = uuid.UUID(organization_id)

    async with session() as db:
        await set_tenant(db, org_uuid)

        weeks = await _weeks_of_history(db, org_uuid)
        sufficient = weeks >= MINIMUM_WEEKS_FOR_OUTCOME_TRACKING
        if not sufficient:
            return {"weeks_of_history": round(weeks, 1), "sufficient": False, "outcomes_written": 0}

        # Scores immutable weekly snapshots (migration 0036), not the live
        # product_demand_signals row: that row is overwritten every week
        # (and its computed_at reset), so measuring from it meant every
        # window looked like it hadn't happened yet and nothing was ever
        # written. Only product-level predictions are snapshotted — a
        # category/neutral_prior fallback was never a per-product
        # prediction, so there is nothing to score it against.
        snapshots = (
            await db.execute(
                select(
                    demand_signal_snapshots.c.id,
                    demand_signal_snapshots.c.product_id,
                    demand_signal_snapshots.c.product_demand_signal_id,
                    demand_signal_snapshots.c.demand_signal,
                    demand_signal_snapshots.c.forecast_rules_version,
                    demand_signal_snapshots.c.snapshot_date,
                )
                .outerjoin(
                    forecast_outcomes,
                    forecast_outcomes.c.demand_signal_snapshot_id == demand_signal_snapshots.c.id,
                )
                .where(
                    demand_signal_snapshots.c.organization_id == org_uuid,
                    forecast_outcomes.c.id.is_(None),  # idempotent — each snapshot scored once
                )
            )
        ).all()

        today = date.today()
        outcomes_written = 0
        for snapshot_id, product_id, signal_id, demand_signal, rules_version, snapshot_date in snapshots:
            period_start = snapshot_date
            period_end = period_start + timedelta(days=OUTCOME_WINDOW_DAYS - 1)
            if today <= period_end + timedelta(days=SALES_SETTLE_DAYS):
                continue  # window not finished (or its sales not settled) yet — next run

            actual_units = await _actual_units_sold(db, org_uuid, product_id, period_start, period_end)

            await db.execute(
                forecast_outcomes.insert().values(
                    organization_id=org_uuid,
                    product_id=product_id,
                    product_demand_signal_id=signal_id,
                    demand_signal_snapshot_id=snapshot_id,
                    predicted_signal=demand_signal,
                    actual_units_sold=actual_units,
                    period_start=period_start,
                    period_end=period_end,
                    forecast_rules_version=rules_version,
                )
            )
            outcomes_written += 1

        await db.commit()

    return {"weeks_of_history": round(weeks, 1), "sufficient": True, "outcomes_written": outcomes_written}


@track_job("forecast_outcomes_tracking")
async def run_forecast_outcomes_tracking() -> dict:
    async with session() as db:
        org_ids = [str(r) for r in (await db.execute(active_organizations())).scalars().all()]

    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _compute_org(org_id)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, same §12 job-table convention
            results[org_id] = {"error": str(exc)}
            failed += 1

    sufficient_count = sum(1 for r in results.values() if r.get("sufficient"))
    return {"organizations": len(org_ids), "failed": failed, "sufficient_orgs": sufficient_count, "results": results}


def run_forecast_outcomes_tracking_sync() -> dict:
    return asyncio.run(run_forecast_outcomes_tracking())
