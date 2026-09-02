"""Reddit ingestion glue — connects RedditConnector (real fetch logic,
app/connectors/reddit.py) to the shared ingest pipeline
(app/ingestion/common.py), same shape as app/ingestion/seed_list.py's
ingest_seed_signals() / app/ingestion/google_trends.py's
ingest_google_trends(). Also updates trend_sources' status/
last_success_at/consecutive_failures directly after each real run — see
google_trends.py's module docstring for why.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.connectors.reddit import RedditConnector, SEED_SUBREDDITS
from app.ingestion.common import ingest_raw_signals, is_source_enabled
from app.models import TrendSource

SOURCE_NAME = "reddit"


async def ingest_reddit(db: AsyncSession) -> dict:
    if not await is_source_enabled(db, SOURCE_NAME):
        return {"inserted": 0, "skipped_existing": 0, "filtered_spam": 0, "filtered_language": 0, "skipped_disabled": True}

    try:
        connector = RedditConnector()
    except RuntimeError as exc:
        # settings.reddit_connector_enabled=False, or credentials missing
        # — the real gate. Not an error condition for the pipeline: one
        # disabled source shouldn't fail run_ingestion_pipeline for every
        # other source.
        return {
            "inserted": 0, "skipped_existing": 0, "filtered_spam": 0, "filtered_language": 0,
            "skipped_disabled": True, "reason": str(exc),
        }

    items, failed_subreddits = await connector.fetch_signals()
    result = await ingest_raw_signals(db, items)
    result["skipped_disabled"] = False
    result["failed_subreddits"] = failed_subreddits
    await _record_run(db, all_failed=len(failed_subreddits) >= len(SEED_SUBREDDITS) and len(SEED_SUBREDDITS) > 0)
    return result


async def _record_run(db: AsyncSession, all_failed: bool) -> None:
    """§32's "auto-disable source after N consecutive failures" — see
    app/ingestion/google_trends.py's identical helper for the full
    reasoning on why this lives here rather than in
    source_health_check's periodic sweep now that this source has real
    run history.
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
