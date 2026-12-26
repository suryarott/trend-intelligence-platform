"""Picks up whatever the separate `ingestion-engine` service has staged
(migration 0017: staged_raw_signals; 0019 adds youtube,
0020 adds keyword_planner, 0021 adds ebay/etsy (all three since removed) —
replacing 0018's amazon/tiktok, removed the same day as apps/ingestion-engine's Botasaurus
anti-detect tier, see that migration's own docstring — to the source
vocabulary) and hands the raw signals to the exact same app/ingestion/
common.py::ingest_raw_signals() every other source already goes through
— a staged row from google_trends/
dataforseo_keywords/apify_* gets identical spam/language/dedup/embed
treatment, regardless of which source produced it.

NOTE — the web scraper and its staged_products output were removed 2026-10-08: nothing ever consumed those rows. The staged_products
table is left in place (data kept), unread.

Replaces app/ingestion/google_trends.py + app/ingestion/reddit.py's direct
API calls (moved to apps/ingestion-engine/ — see that service's README).
This app no longer knows how to reach any external source; it only knows
how to read what's staged.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select, update

from app.config import settings
from app.ingestion.common import ingest_raw_signals, is_source_enabled
from app.ingestion.sources import ENGINE_SOURCES, SOURCE_DATAFORSEO_KEYWORDS
from app.models import StagedRawSignal, TrendSource
from sqlalchemy.ext.asyncio import AsyncSession

# One pickup cycle's ceiling per source — this runs every 30 min
# (app/worker.py's beat_schedule, same cadence as the rest of ingestion),
# so an unbounded backlog would rather show up as "still catching up next
# cycle" than as one cycle trying to embed thousands of rows at once.
_BATCH_LIMIT_PER_SOURCE = 500

_MONTH = re.compile(r"-\d{4}-\d{2}$")


def _live_id(source: str, external_id: str | None) -> str | None:
    """The engine stages a phrase's search volume once a month (`keyword-<phrase>-2026-12`); the live signal is one per phrase,
    refreshed in place, because a trend's total_engagement adds up its signals."""
    return _MONTH.sub("", external_id) if source == SOURCE_DATAFORSEO_KEYWORDS and external_id else external_id


async def ingest_staged_signals(db: AsyncSession) -> dict:
    results: dict[str, dict] = {}

    for source in ENGINE_SOURCES:
        enabled = await is_source_enabled(db, source)
        if not enabled:
            # Disabled = paused, not discarded — these rows stay
            # unprocessed so re-enabling the source picks them back up,
            # same intent as every other [Disable] in §27.21.
            results[source] = {
                "inserted": 0, "skipped_existing": 0, "filtered_spam": 0,
                "filtered_language": 0, "skipped_disabled": True,
            }
            continue

        rows = (
            (
                await db.execute(
                    select(StagedRawSignal)
                    .where(StagedRawSignal.source == source, StagedRawSignal.processed_at.is_(None))
                    .order_by(StagedRawSignal.scraped_at)
                    .limit(_BATCH_LIMIT_PER_SOURCE)
                )
            )
            .scalars()
            .all()
        )

        if not rows:
            # Nothing new this cycle. Deliberately NOT touched: whether
            # that means the engine is idle, still warming up, or actually
            # failing is something this side of the boundary has no way to
            # tell — only apps/ingestion-engine/ can see its own scrape
            # outcomes. Flipping status to DOWN on silence would be a
            # fabricated signal, not an observed one. A [NOT YET
            # IMPLEMENTED]-real gap: cross-service health reporting (the
            # engine pushing its own run outcomes somewhere this app can
            # read) would close this; nothing here should pretend to.
            continue

        items = [(source, _live_id(source, r.external_id), r.raw_text, r.engagement, _evidence(r)) for r in rows]
        result = await ingest_raw_signals(db, items)
        result["skipped_disabled"] = False
        results[source] = result

        row_ids = [r.id for r in rows]
        await db.execute(
            update(StagedRawSignal).where(StagedRawSignal.id.in_(row_ids)).values(processed_at=datetime.now(timezone.utc))
        )
        await db.commit()

        await _record_run(db, source, all_failed=False)

    return results


def _evidence(row: StagedRawSignal) -> dict:
    """Migration 0037's evidence columns, carried from the staged row onto
    raw_signals unchanged; scraped_at becomes observed_at."""
    return {
        "url": row.url,
        "published_at": row.published_at,
        "query": row.query,
        "metrics": row.metrics,
        "collector": row.collector,
        "collector_run_id": row.collector_run_id,
        "query_set_version": row.query_set_version,
        "observed_at": row.scraped_at,
    }


async def _record_run(db: AsyncSession, source: str, all_failed: bool) -> None:
    """Same auto-disable-after-N-consecutive-failures shape as
    app/ingestion/google_trends.py's old _record_run() — kept here since
    this is now the only place any of these engine sources' health gets
    observed from. `all_failed` stays unused for the positive path (a
    successful pickup always resets the counter); see this module's own
    comment above on why a *quiet* cycle can't honestly be scored either
    way.
    """
    source_row = await db.scalar(select(TrendSource).where(TrendSource.name == source))
    if source_row is None:
        return
    if all_failed:
        source_row.consecutive_failures += 1
        if source_row.consecutive_failures >= settings.trend_source_max_consecutive_failures:
            source_row.status = "DISABLED"
            source_row.enabled = False
        else:
            source_row.status = "DOWN"
    else:
        source_row.consecutive_failures = 0
        source_row.status = "UP"
        source_row.last_success_at = datetime.now(timezone.utc)
    await db.commit()
