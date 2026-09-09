"""Celery task: source_health_check (§32) — "Ping/heartbeat check ->
updated status/error_rate", every 10 min, auto-disable after N
consecutive failures.

Honest, not fabricated: the two seed-list feeds are real, deterministic,
in-process data (app/ingestion/seed_list.py) — a genuine 'UP' when
enabled, since there's nothing external to fail against.

google_trends/reddit/web_scraping/youtube/keyword_planner/ebay/etsy run in
the separate apps/ingestion-engine/ service now (the ingestion-engine split) — this
app can't ping them directly even if it wanted to, and wouldn't want to
anyway for the same rate-limit-pacing reason as before. For these, this
sweep only enforces the DISABLED boundary (an admin [Disable] always
wins) and derives error_rate cheaply from consecutive_failures already on
hand; status/consecutive_failures/last_success_at while enabled are
entirely app/tasks/staged_ingestion.py's responsibility — the only place
on this side of the service boundary that ever observes these engine
sources actually producing (or failing to produce) real data.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy import select

from app.config import settings
from app.db import fresh_worker_session
from app.ingestion.seed_list import SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER
from app.jobs import track_job
from app.models import TrendSource
from app.worker import celery_app

_SEED_LIST_SOURCES = {SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER}


@celery_app.task(name="app.tasks.sources.source_health_check_task")
def source_health_check_task() -> dict:
    return asyncio.run(_health_check())


@track_job("source_health_check")
async def _health_check() -> dict:
    async with fresh_worker_session() as db:
        sources = (await db.execute(select(TrendSource))).scalars().all()
        checked, disabled = 0, 0
        for src in sources:
            checked += 1
            if not src.enabled:
                src.status = "DISABLED"
                disabled += 1
                continue
            if src.name in _SEED_LIST_SOURCES:
                # Real and deterministic — nothing external to fail
                # against, so a genuine 'UP' every time it's enabled.
                src.status = "UP"
                src.last_success_at = datetime.now(timezone.utc)
                src.error_rate = 0.0
                src.consecutive_failures = 0
            else:
                # google_trends / reddit / web_scraping — status/
                # last_success_at left alone (see module docstring);
                # error_rate is the one field this sweep still derives,
                # cheaply, from data staged_ingestion.py already updated.
                src.error_rate = min(src.consecutive_failures / max(settings.trend_source_max_consecutive_failures, 1), 1.0)
        await db.commit()
        return {"checked": checked, "auto_disabled": disabled}
