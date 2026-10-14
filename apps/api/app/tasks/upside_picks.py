"""Celery task: record_upside_picks — keep what each client's upside list (app/upside.py) showed this week, so the picks can be compared
with what happened 28 days later. One row per product per week (re-running in the same week adds nothing)."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.models import Organization, UpsidePick
from app.org_status import active_organization_ids
from app.upside import build_upside
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.upside_picks.record_upside_picks_task")
def record_upside_picks_task() -> dict:
    return asyncio.run(record_upside_picks())


@track_job("record_upside_picks")
async def record_upside_picks() -> dict:
    today = datetime.now(timezone.utc).date()
    week = today - timedelta(days=today.weekday())
    async with fresh_worker_session() as db:
        org_ids = list((await db.execute(active_organization_ids())).scalars().all())
    recorded, failed = 0, 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                org = await db.get(Organization, org_id)
                for position, item in enumerate((await build_upside(db, org, today)).items, start=1):
                    parts = {"sales_speed": item.sales_speed, "virality": item.virality, "returns": item.returns,
                             "monthly_upside": item.monthly_upside, "social_growth_pct": item.social_growth_pct, "chart_rank": item.chart_rank,
                             "creator_mentions": item.creator_mentions}
                    result = await db.execute(pg_insert(UpsidePick).values(
                        organization_id=org_id, week=week, asin=item.asin, title=item.title, position=position, score=item.score, parts=parts,
                        price=item.price, bought_past_month=item.bought_past_month,
                    ).on_conflict_do_nothing(index_elements=["organization_id", "week", "asin"]))
                    recorded += result.rowcount or 0
                await db.commit()
        except Exception:  # noqa: BLE001 — one client's failure does not stop the others
            logger.exception("upside picks failed for %s", org_id)
            failed += 1
    return {"organizations": len(org_ids), "recorded": recorded, "failed": failed, "week": week.isoformat()}
