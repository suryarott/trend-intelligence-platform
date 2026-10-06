"""Score the saved forecasts and recommendations against what actually sold (app/outcome_ledger.py).

Runs daily and is idempotent: a forecast week is scored when it is over and the client's sales data reaches it, a
recommendation when the days its order had to cover are over. Each score is written once and never revised. Costs
nothing and calls nothing outside.
"""

from __future__ import annotations

import asyncio
import logging

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.org_status import active_organization_ids
from app.outcome_ledger import score_due_outcomes
from app.product_forecasts import today_utc
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.outcomes.score_outcomes_task")
def score_outcomes_task() -> dict:
    return asyncio.run(score_outcomes())


@track_job("score_outcomes")
async def score_outcomes() -> dict:
    today = today_utc()
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    forecast_weeks = recommendations = failed = 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                result = await score_due_outcomes(db, org_id, today)
                await db.commit()
            forecast_weeks += result["forecast_weeks_scored"]
            recommendations += result["recommendations_scored"]
        except Exception:  # noqa: BLE001 — one organization's failure isolated
            logger.exception("outcome scoring failed for organization %s", org_id)
            failed += 1
    return {"forecast_weeks_scored": forecast_weeks, "recommendations_scored": recommendations, "organizations_failed": failed, "on": today.isoformat()}
