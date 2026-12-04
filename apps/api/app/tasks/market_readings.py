"""Celery task: compute_market_readings — every search phrase's daily market reading (app/market_readings.py), for the days
the scrape feed may still have re-read (scrape_feed_lookback_days in the ingestion engine: 3), so a late day is filled in."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from app.config import settings
from app.db import fresh_worker_session
from app.jobs import track_job
from app.market_readings import upsert_readings
from app.worker import celery_app

DAYS_RECOMPUTED = 3


@celery_app.task(name="app.tasks.market_readings.compute_market_readings_task")
def compute_market_readings_task() -> dict:
    return asyncio.run(compute_market_readings())


@track_job("compute_market_readings")
async def compute_market_readings() -> dict:
    since = datetime.now(timezone.utc).date() - timedelta(days=DAYS_RECOMPUTED - 1)
    async with fresh_worker_session() as db:
        written = await upsert_readings(db, since, settings.market)
        await db.commit()
    return {"since": since.isoformat(), "market": settings.market, "readings": written}
