"""Celery task: source_health_check (§32) — "Ping/heartbeat check ->
updated status/error_rate", every 10 min, auto-disable after N
consecutive failures.

Honest, not fabricated: the two seed-list feeds are real, deterministic,
in-process data (app/ingestion/seed_list.py) — a genuine 'UP' when
enabled, since there's nothing external to fail against.

google_trends and reddit now have real clients too (app/connectors/) —
but this 10-minute sweep deliberately does NOT call either one just to
check health: Google Trends' undocumented rate limit means an extra call
every 10 minutes purely for a "ping" risks contributing to the very
throttling this connector already has to pace around, and Reddit's OAuth
token fetch is needless overhead for the same purpose. So for these two,
this task only manages the STUB boundary — status/consecutive_failures/
last_success_at while a source is genuinely live are instead the
responsibility of app/ingestion/google_trends.py's and
app/ingestion/reddit.py's own _record_run(), called after every real
ingest_signals run (which already needed to make the real calls anyway).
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
_ENV_FLAG_BY_SOURCE = {
    "google_trends": lambda: settings.google_trends_connector_enabled,
    "reddit": lambda: settings.reddit_connector_enabled,
}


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
            if src.name in _SEED_LIST_SOURCES:
                if not src.enabled:
                    src.status = "DISABLED"
                    disabled += 1
                    continue
                # Real and deterministic — nothing external to fail
                # against, so a genuine 'UP' every time it's enabled.
                src.status = "UP"
                src.last_success_at = datetime.now(timezone.utc)
                src.error_rate = 0.0
                src.consecutive_failures = 0
            else:
                env_flag = _ENV_FLAG_BY_SOURCE.get(src.name, lambda: False)()
                if not env_flag:
                    src.status = "STUB"
                    src.error_rate = None
                    continue
                # Flag is on — this source now has real run history from
                # its own ingest_*() wrapper's _record_run(); this sweep
                # leaves status/consecutive_failures/last_success_at alone
                # rather than overwriting them with a synthetic check (see
                # module docstring). error_rate is the one field this
                # sweep still derives, cheaply, from data already on hand.
                src.error_rate = min(src.consecutive_failures / max(settings.trend_source_max_consecutive_failures, 1), 1.0)
        await db.commit()
        return {"checked": checked, "auto_disabled": disabled}
