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

from app.db import forecast_outcomes, organizations, product_demand_signals, sales_history, session, set_tenant
from app.jobs import track_job

# §3.2's own threshold — "8-12 weeks of sales history" is the minimum the
# plan doc (and the research it cites) calls reliable at all. [ASSUMPTION],
# same caveat every other scoring/threshold constant in this codebase
# carries — §6 of the plan doc flags the exact number as still open;
# starting at the low end of the doc's own 8-12 week range rather than
# guessing a fresh one.
MINIMUM_WEEKS_FOR_OUTCOME_TRACKING = 8

# How far back a DemandSignal's "actual demand" is measured — matches the
# weekly cadence both this job and demand_signal.py run on, not the longer
# trend_window_weeks purchase_recommendation.py uses for purchase quantity.
OUTCOME_WINDOW_DAYS = 7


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

        # Only product-level signals are worth checking against actual
        # sales — a category/neutral_prior fallback row was never a
        # per-product prediction to begin with (jobs/demand_signal.py's
        # own signal_level distinction), so there's nothing to score it
        # against.
        signals = (
            await db.execute(
                select(
                    product_demand_signals.c.id,
                    product_demand_signals.c.product_id,
                    product_demand_signals.c.demand_signal,
                    product_demand_signals.c.forecast_rules_version,
                    product_demand_signals.c.computed_at,
                ).where(
                    product_demand_signals.c.organization_id == org_uuid,
                    product_demand_signals.c.signal_level == "product",
                )
            )
        ).all()

        outcomes_written = 0
        for signal_id, product_id, demand_signal, rules_version, computed_at in signals:
            already_logged = await db.scalar(
                select(forecast_outcomes.c.id).where(forecast_outcomes.c.product_demand_signal_id == signal_id)
            )
            if already_logged is not None:
                continue  # idempotent — safe to re-run, same convention as dedup_trends

            period_start = computed_at.date()
            period_end = period_start + timedelta(days=OUTCOME_WINDOW_DAYS)
            if period_end > date.today():
                continue  # the outcome window hasn't finished yet — check again next run

            actual_units = await _actual_units_sold(db, org_uuid, product_id, period_start, period_end)

            await db.execute(
                forecast_outcomes.insert().values(
                    organization_id=org_uuid,
                    product_id=product_id,
                    product_demand_signal_id=signal_id,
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
        org_ids = [str(r) for r in (await db.execute(select(organizations.c.id))).scalars().all()]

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
