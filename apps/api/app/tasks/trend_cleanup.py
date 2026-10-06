"""One-off cleanup of "rising search" signals that are not about their product.

The ingestion filter (app/ingestion/common.py) now keeps new ones out, but trends built from the old ones
("learn golang" under "protein powder") are still stored and fill the Trends Explorer. This marks those signals as
spam, detaches them from their trends, recomputes each trend's counts and retires a trend left with no signals
(status "merged" with nothing merged into it, which every query in the app already treats as "not a live trend").

Idempotent and safe to run any time: it only touches signals that are rising-search texts, not already spam, whose
query shares no word with its product, and which the rule or the model calls unrelated. Run it once after the
filter ships (Celery: app.tasks.trend_cleanup.retire_unrelated_rising_signals_task); it is not scheduled because
new signals are judged when they arrive.
"""

from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.db import fresh_worker_session
from app.ingestion.common import looks_unrelated
from app.jobs import track_job
from app.models import RawSignal, Trend
from app.tasks.detection import _recompute_trend_stats
from app.worker import celery_app

logger = logging.getLogger(__name__)

RETIRED_NOTE = {"retired": "all of its signals were unrelated rising searches (cleanup 2026-10-05)"}


@celery_app.task(name="app.tasks.trend_cleanup.retire_unrelated_rising_signals_task")
def retire_unrelated_rising_signals_task() -> dict:
    return asyncio.run(retire_unrelated_rising_signals())


@track_job("retire_unrelated_rising_signals")
async def retire_unrelated_rising_signals() -> dict:
    async with fresh_worker_session() as db:
        candidates = (
            await db.execute(
                select(RawSignal).where(RawSignal.is_spam.is_(False), RawSignal.raw_text.like("%is a rising search query related to%"))
            )
        ).scalars().all()
        flagged, trend_ids = 0, set()
        for signal in candidates:
            if not await looks_unrelated(signal.raw_text):
                continue
            signal.is_spam = True
            signal.embedding = None
            if signal.trend_id is not None:
                trend_ids.add(signal.trend_id)
                signal.trend_id = None
            flagged += 1
        await db.flush()

        retired = 0
        for trend_id in trend_ids:
            trend = await db.get(Trend, trend_id)
            if trend is None or trend.status == "merged":
                continue
            await _recompute_trend_stats(db, trend)
            if trend.signal_count == 0:
                trend.status = "merged"
                trend.attributes = {**(trend.attributes or {}), **RETIRED_NOTE}
                retired += 1
        await db.commit()
    logger.info("trend cleanup: %d unrelated signals flagged, %d trends retired", flagged, retired)
    return {"checked": len(candidates), "signals_flagged": flagged, "trends_retired": retired}
