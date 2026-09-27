"""Celery task: compute_lifecycle (§15) — EMERGING -> ACCELERATING -> PEAK
-> DECLINING, with a terminal DORMANT after prolonged declining.

`signal_volume` is a PER-PERIOD (daily) count, not a running cumulative
total — re-read carefully, because it's easy to assume the opposite. The
spec's own DORMANT rule ("volume(t) < 0.1 * rolling_max") only makes sense
if volume can fall from its peak; a monotonically-increasing cumulative
count never could. So every run's first step snapshots TODAY's count of
newly-ingested signals per trend into trend_metrics, and velocity/
acceleration are derived from that day-over-day series, not from
Trend.signal_count (which stays the all-time cumulative total —
unaffected by this job).

Two things the pseudocode leaves unstated, resolved here and documented
rather than silently picked:

1. "velocity_7d ~ 0 (within ±10%)" for PEAK doesn't say ±10% of what.
   Read as ±10% of rolling_max (the trend's own historical peak volume) —
   a day-over-day change that's small relative to the trend's own scale,
   not a fixed absolute band that would mean something different for a
   niche trend than a viral one.

2. The four stage conditions (EMERGING/ACCELERATING/PEAK/DECLINING) don't
   cover every case — a trend past its first 14 days, growing but
   decelerating (velocity_7d > 0, acceleration <= 0), and not within 10%
   of its rolling max matches none of them. Rather than invent a fifth
   rule the spec doesn't state, this keeps the trend's PREVIOUS stage
   unchanged when no condition matches (and records nothing new in
   trend_lifecycle_events, since nothing changed) rather than forcing a
   classification the pseudocode doesn't actually specify.

3. Which day gets classified. This job runs at 03:00 UTC. It used to
   snapshot "today" — i.e. only the signals ingested between 00:00 and
   03:00 — and never revisit that row, so every day's stored volume was a
   ~3-hour slice (worse for sources that land later in the day, like the
   07:30 Apify pull) and velocity compared a partial day against partial
   days. Now each run re-counts a trailing window of recent days
   (_FINALIZE_LOOKBACK_DAYS, so signals that detection attaches to a trend
   a day or two after ingestion, and posts that arrive days after they
   were published, are still counted on the right day) and classifies the stage as of YESTERDAY — the most recent
   COMPLETE UTC day. Today's partial row is still stored (the UI can show
   it) but is never used for velocity.

4. Which timestamp a signal counts on (migration 0037): its
   published_at when the platform gave one, else ingested_at — and never
   later than ingested_at (a clock-skewed "future" post counts on arrival).
   Bucketing purely by ingestion time made an old post picked up today
   (live: a 2022 YouTube video, a 2024 tweet) look like a new mention
   today, so any backfill read as a spike.

source_breadth counts source FAMILIES, not connector names — see
app/ingestion/sources.py's SOURCE_FAMILIES.

Same fresh_worker_session()/get_llm_client()-per-item patterns as
app/tasks/detection.py.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.db import fresh_worker_session
from app.ingestion.sources import distinct_source_families
from app.jobs import track_job
from app.models import RawSignal, Trend, TrendLifecycleEvent, TrendMetric
from app.worker import celery_app

_ROLLING_WINDOW_DAYS = 90
_PEAK_BAND_FRACTION = 0.10  # ±10% of rolling_max — see module docstring, point 1
_EMERGING_WINDOW_DAYS = 14
_DORMANT_DECLINE_DAYS = 21
_DORMANT_VOLUME_FRACTION = 0.10  # volume(t) < 10% of rolling_max
# Days before today that every run re-counts — see module docstring, point 3.
# 14 = the oldest day velocity/acceleration read (t-14), so all three of
# their inputs are always counted the same way, including posts that
# arrive days after they were published.
_FINALIZE_LOOKBACK_DAYS = 14


@celery_app.task(name="app.tasks.lifecycle.compute_lifecycle_task")
def compute_lifecycle_task() -> dict:
    return asyncio.run(_compute_lifecycle())


@track_job("compute_lifecycle")
async def _compute_lifecycle() -> dict:
    today = datetime.now(timezone.utc).date()
    # Classify on the last COMPLETE day — see module docstring, point 3.
    as_of = today - timedelta(days=1)
    async with fresh_worker_session() as db:
        trends = (await db.execute(select(Trend).where(Trend.status != "merged"))).scalars().all()

        snapshotted = await _snapshot_recent_days(db, [t.id for t in trends], today)

        computed, skipped_insufficient_data, transitioned = 0, 0, 0
        for trend in trends:
            metrics_by_date = await _load_metrics(db, trend.id, as_of)
            if as_of not in metrics_by_date:
                # _snapshot_recent_days writes a row (possibly zero) for
                # every trend and every day in its window, so this only
                # fires if that somehow didn't happen; defensive.
                skipped_insufficient_data += 1
                continue

            stage = await _determine_stage(db, trend, as_of, metrics_by_date)
            computed += 1
            if stage is not None and stage != trend.lifecycle_stage:
                trend.lifecycle_stage = stage
                db.add(TrendLifecycleEvent(trend_id=trend.id, stage=stage))
                transitioned += 1

        await db.commit()
        return {
            "as_of": as_of.isoformat(),
            "snapshotted": snapshotted,
            "computed": computed,
            "transitioned": transitioned,
            "skipped_insufficient_data": skipped_insufficient_data,
        }


async def _snapshot_recent_days(db, trend_ids: list, today: date) -> int:
    """Upserts one trend_metrics row per trend per day for
    today-_FINALIZE_LOOKBACK_DAYS .. today, from a fresh count of the
    raw_signals attached to that trend whose event time (module docstring,
    point 4) falls on that UTC day.
    Idempotent: re-running just recomputes the same rows, and days that
    were partial on an earlier run are overwritten with their final count.
    Returns the number of rows written.
    """
    if not trend_ids:
        return 0
    days = [today - timedelta(days=n) for n in range(_FINALIZE_LOOKBACK_DAYS, -1, -1)]
    window_start = datetime.combine(days[0], datetime.min.time(), tzinfo=timezone.utc)

    # LEAST ignores NULLs: published_at when present and not in the
    # future relative to ingestion, else ingested_at.
    event_time = func.least(RawSignal.published_at, RawSignal.ingested_at)
    rows = (
        await db.execute(
            select(RawSignal.trend_id, event_time, RawSignal.source).where(
                RawSignal.trend_id.in_(trend_ids),
                event_time >= window_start,
            )
        )
    ).all()
    volume: dict[tuple, int] = {}
    sources: dict[tuple, list[str]] = {}
    for trend_id, happened_at, source in rows:
        key = (trend_id, happened_at.astimezone(timezone.utc).date())
        volume[key] = volume.get(key, 0) + 1
        sources.setdefault(key, []).append(source)

    existing = {
        (m.trend_id, m.period_date): m
        for m in (
            await db.execute(
                select(TrendMetric).where(TrendMetric.trend_id.in_(trend_ids), TrendMetric.period_date >= days[0])
            )
        )
        .scalars()
        .all()
    }

    written = 0
    for trend_id in trend_ids:
        for day in days:
            key = (trend_id, day)
            signal_volume = volume.get(key, 0)
            source_breadth = len(distinct_source_families(sources.get(key, [])))
            row = existing.get(key)
            if row is not None:
                row.signal_volume = signal_volume
                row.source_breadth = source_breadth
            else:
                db.add(
                    TrendMetric(
                        trend_id=trend_id,
                        period_date=day,
                        signal_volume=signal_volume,
                        source_breadth=source_breadth,
                    )
                )
            written += 1
    await db.flush()
    return written


async def _load_metrics(db, trend_id, as_of: date) -> dict[date, TrendMetric]:
    window_start = as_of - timedelta(days=_ROLLING_WINDOW_DAYS)
    rows = (
        (
            await db.execute(
                select(TrendMetric).where(
                    TrendMetric.trend_id == trend_id,
                    TrendMetric.period_date >= window_start,
                    TrendMetric.period_date <= as_of,
                )
            )
        )
        .scalars()
        .all()
    )
    return {row.period_date: row for row in rows}


def _volume_on(metrics_by_date: dict[date, TrendMetric], day: date) -> float:
    """Missing days are real zeros (no signals that day), not unknowns —
    see module docstring."""
    row = metrics_by_date.get(day)
    return float(row.signal_volume) if row is not None else 0.0


async def _determine_stage(db, trend: Trend, as_of: date, metrics_by_date: dict[date, TrendMetric]) -> str | None:
    volume_t = _volume_on(metrics_by_date, as_of)
    volume_t7 = _volume_on(metrics_by_date, as_of - timedelta(days=7))
    volume_t14 = _volume_on(metrics_by_date, as_of - timedelta(days=14))

    velocity_7d = (volume_t - volume_t7) / 7
    velocity_prev7d = (volume_t7 - volume_t14) / 7
    acceleration = velocity_7d - velocity_prev7d

    rolling_max = max((m.signal_volume for m in metrics_by_date.values()), default=0.0)
    days_since_first_detected = (as_of - trend.created_at.date()).days

    stage: str | None
    if days_since_first_detected < _EMERGING_WINDOW_DAYS and velocity_7d > 0:
        stage = "EMERGING"
    elif velocity_7d > 0 and acceleration > 0:
        stage = "ACCELERATING"
    elif rolling_max > 0 and abs(velocity_7d) <= _PEAK_BAND_FRACTION * rolling_max and volume_t >= rolling_max * (
        1 - _PEAK_BAND_FRACTION
    ):
        stage = "PEAK"
    elif velocity_7d < 0:
        stage = "DECLINING"
    else:
        # Underspecified by §15's own pseudocode — see module docstring,
        # point 2. Retain whatever stage this trend already had.
        stage = trend.lifecycle_stage

    if stage == "DECLINING":
        stage = await _apply_dormant_override(db, trend, as_of, volume_t, rolling_max)

    return stage


async def _apply_dormant_override(db, trend: Trend, as_of: date, volume_t: float, rolling_max: float) -> str:
    """DECLINING -> DORMANT once it's been continuously DECLINING for more
    than 21 days AND as_of's volume has fallen under 10% of the trend's
    own historical peak.

    "Continuously" is checked against trend_lifecycle_events. The trend's
    own creation date is deliberately NOT used as a fallback "declining
    since" — the first time a trend is EVER classified as DECLINING (no
    prior event at all, or the most recent event was some other stage),
    there is zero evidence it was declining before this exact moment, no
    matter how old the trend is. Using created_at there would wrongly
    DORMANT a trend on its very first DECLINING classification if it
    simply happens to be more than 21 days old (hit for real: a synthetic
    trend backdated 30 days for lifecycle testing got DORMANT instead of
    DECLINING on its first-ever run). Only once the most recent recorded
    event is itself DECLINING does "how long" become a meaningful
    question — answered by the earliest event in that unbroken run.
    """
    if rolling_max <= 0 or volume_t >= _DORMANT_VOLUME_FRACTION * rolling_max:
        return "DECLINING"

    most_recent_event = await db.scalar(
        select(TrendLifecycleEvent)
        .where(TrendLifecycleEvent.trend_id == trend.id)
        .order_by(TrendLifecycleEvent.changed_at.desc())
        .limit(1)
    )
    if most_recent_event is None or most_recent_event.stage != "DECLINING":
        return "DECLINING"  # first moment of this decline — no duration yet

    last_non_declining = await db.scalar(
        select(TrendLifecycleEvent)
        .where(TrendLifecycleEvent.trend_id == trend.id, TrendLifecycleEvent.stage != "DECLINING")
        .order_by(TrendLifecycleEvent.changed_at.desc())
        .limit(1)
    )
    if last_non_declining is not None:
        declining_since = last_non_declining.changed_at
    else:
        # Every recorded event for this trend has been DECLINING — measure
        # from the earliest one, not from trend.created_at.
        earliest_declining = await db.scalar(
            select(TrendLifecycleEvent)
            .where(TrendLifecycleEvent.trend_id == trend.id, TrendLifecycleEvent.stage == "DECLINING")
            .order_by(TrendLifecycleEvent.changed_at.asc())
            .limit(1)
        )
        declining_since = earliest_declining.changed_at

    days_declining = (datetime.now(timezone.utc) - declining_since).days
    return "DORMANT" if days_declining > _DORMANT_DECLINE_DAYS else "DECLINING"
