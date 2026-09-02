"""Google Trends ingestion glue — connects GoogleTrendsConnector (real
fetch logic, app/connectors/google_trends.py) to the shared ingest
pipeline (app/ingestion/common.py), same shape as
app/ingestion/seed_list.py's ingest_seed_signals(). Also updates
trend_sources' status/last_success_at/consecutive_failures directly
after each real run, since this source now has genuine run history to
report — source_health_check's own periodic sweep (app/tasks/sources.py)
only ever reported 'STUB' for this source before real credentials
existed to run anything against.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.connectors.google_trends import GoogleTrendsConnector, SEED_KEYWORDS
from app.ingestion.common import ingest_raw_signals, is_source_enabled
from app.models import TrendSource

SOURCE_NAME = "google_trends"


async def ingest_google_trends(db: AsyncSession) -> dict:
    if not await is_source_enabled(db, SOURCE_NAME):
        return {"inserted": 0, "skipped_existing": 0, "filtered_spam": 0, "filtered_language": 0, "skipped_disabled": True}

    try:
        connector = GoogleTrendsConnector()
    except RuntimeError as exc:
        # settings.google_trends_connector_enabled=False — the real gate
        # (see that flag's own docstring on why a UI toggle can't override
        # it). Not an error condition for the pipeline: one disabled
        # source shouldn't fail run_ingestion_pipeline for every other
        # source.
        return {
            "inserted": 0, "skipped_existing": 0, "filtered_spam": 0, "filtered_language": 0,
            "skipped_disabled": True, "reason": str(exc),
        }

    items, failed_keywords = await connector.fetch_signals()
    result = await ingest_raw_signals(db, items)
    result["skipped_disabled"] = False
    result["failed_keywords"] = failed_keywords
    await _record_run(db, all_failed=len(failed_keywords) >= len(SEED_KEYWORDS) and len(SEED_KEYWORDS) > 0)
    return result


async def _record_run(db: AsyncSession, all_failed: bool) -> None:
    """§32's "auto-disable source after N consecutive failures" — same
    threshold source_health_check enforces for a fully-stubbed source
    (app/tasks/sources.py), applied here instead now that this source has
    real run history: source_health_check's periodic sweep deliberately
    leaves consecutive_failures/status alone for this source once its env
    flag is on (see that task's own comment), since a 10-minute "ping"
    sweep calling the real Trends API just to check health would itself
    risk the rate-limit this connector already has to be careful about.
    """
    source = await db.scalar(select(TrendSource).where(TrendSource.name == SOURCE_NAME))
    if source is None:
        return
    if all_failed:
        source.consecutive_failures += 1
        if source.consecutive_failures >= settings.trend_source_max_consecutive_failures:
            source.status = "DISABLED"
            source.enabled = False
        else:
            source.status = "DOWN"
    else:
        source.consecutive_failures = 0
        source.status = "UP"
        source.last_success_at = datetime.now(timezone.utc)
    await db.commit()
