"""Lifecycle day counting — regression tests for the 2026-09-27 fixes:
full UTC days (not the 00:00-03:00 slice the 03:00 job used to see),
publish-time bucketing, and source families."""

import uuid
from datetime import datetime, timedelta, timezone

from app.tasks.lifecycle import _compute_lifecycle


async def _signal(conn, trend_id, source, ingested_at, published_at=None):
    await conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, trend_id, ingested_at, published_at) "
        "VALUES ($1, $2, 'test signal text', $3, $4, $5)",
        source, f"test-{uuid.uuid4()}", trend_id, ingested_at, published_at,
    )


async def _metrics(conn, trend_id):
    rows = await conn.fetch("SELECT period_date, signal_volume, source_breadth FROM trend_metrics WHERE trend_id = $1", trend_id)
    return {r["period_date"]: (r["signal_volume"], r["source_breadth"]) for r in rows}


async def test_counts_whole_day_by_publish_time_and_family(admin_conn, make_trend):
    now = datetime.now(timezone.utc)
    yesterday_8am = (now - timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
    trend_id = await make_trend(created_at=now - timedelta(days=30))
    try:
        # 08:00-17:00 yesterday — invisible to the old 03:00 "today only" count.
        for i, source in enumerate(["reddit", "apify_reddit", "tiktok_like", "apify_reddit"]):
            await _signal(admin_conn, trend_id, source, yesterday_8am + timedelta(hours=i * 3))
        await _signal(admin_conn, trend_id, "apify_youtube", yesterday_8am, datetime(2022, 4, 7, tzinfo=timezone.utc))
        await _signal(admin_conn, trend_id, "apify_x", yesterday_8am, yesterday_8am - timedelta(days=2))
        await _signal(admin_conn, trend_id, "apify_x", yesterday_8am, now + timedelta(days=5))  # clock skew

        result = await _compute_lifecycle()
        assert result["as_of"] == yesterday_8am.date().isoformat()

        metrics = await _metrics(admin_conn, trend_id)
        # 4 on the day + the future-dated one (counted on arrival); the 2022
        # video is NOT today's news; reddit+apify_reddit are one family.
        assert metrics[yesterday_8am.date()] == (5, 3)
        assert metrics[(yesterday_8am - timedelta(days=2)).date()] == (1, 1)
        assert len(metrics) == 15  # today + 14 recounted days
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE trend_id = $1", trend_id)


async def test_rerun_overwrites_partial_day_with_final_count(admin_conn, make_trend):
    now = datetime.now(timezone.utc)
    yesterday = now - timedelta(days=1)
    trend_id = await make_trend(created_at=now - timedelta(days=30))
    try:
        await _signal(admin_conn, trend_id, "reddit", yesterday.replace(hour=1))
        await _compute_lifecycle()
        await _signal(admin_conn, trend_id, "youtube", yesterday.replace(hour=20))  # arrives later
        await _compute_lifecycle()
        assert (await _metrics(admin_conn, trend_id))[yesterday.date()] == (2, 2)
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE trend_id = $1", trend_id)
