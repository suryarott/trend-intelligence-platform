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
from collections import defaultdict
from datetime import datetime, timezone

from sqlalchemy import delete, func, select, update

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.ingestion.common import looks_unrelated
from app.jobs import track_job
from app.llm import get_embedding_client
from app.models import Opportunity, RawSignal, Trend, TrendProductMapping
from app.opportunity_cleanup import EXPIRED
from app.org_status import active_organization_ids
from app.signal_text import topic_text
from app.tasks.detection import _cosine, _mean_embedding, _recompute_trend_stats
from app.worker import celery_app

logger = logging.getLogger(__name__)

RETIRED_NOTE = {"retired": "all of its signals were unrelated rising searches (cleanup 2026-10-05)"}
REGROUPED_NOTE = {"retired": "its signals did not share one topic when read as topic words; they were released to be grouped again (regroup 2026-10-12)"}
# Fewer than this share of a trend's signals near the trend's own centre: a pile of unrelated posts, not one topic.
COHERENT_SHARE = 0.5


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


@celery_app.task(name="app.tasks.trend_cleanup.regroup_incoherent_trends_task")
def regroup_incoherent_trends_task(apply: bool = False) -> dict:
    return asyncio.run(regroup_incoherent_trends(apply))


@track_job("regroup_incoherent_trends")
async def regroup_incoherent_trends(apply: bool = False) -> dict:
    """Brings the stored signals up to the topic-words embedding (app/signal_text.py) and retires the trends that were only
    a pile of unrelated signals. Run once after that change ships: it only changes what is stored for NEW signals, so a trend
    built from the old text stays as it was until this runs. Dry run unless `apply`: nothing is written, the result lists
    every trend with the share of its signals that sit near its own centre.

    Applied: every signal is re-embedded from its topic words; a trend where fewer than COHERENT_SHARE of its signals reach
    the clustering bar of its own centre is retired (status "merged") and its signals are released, so the next detect_trends
    groups them again under the current rules; the other trends get their centre recomputed; every client's mappings to
    retired trends are removed and the opportunities built on them expire. Safe to run again: re-embedding the same words gives
    the same vectors, and retired trends are not looked at twice."""
    embedder = get_embedding_client()
    bar = settings.trend_cluster_similarity_threshold
    async with fresh_worker_session() as db:
        signals = (await db.execute(select(RawSignal).where(RawSignal.is_spam.is_(False), RawSignal.embedding.is_not(None)))).scalars().all()
        vectors = {s.id: await embedder.embed_document(topic_text(s.raw_text)) for s in signals}
        trends = {t.id: t for t in (await db.execute(select(Trend).where(Trend.status != "merged"))).scalars().all()}
        members: dict = defaultdict(list)
        for s in signals:
            if s.trend_id in trends:
                members[s.trend_id].append(s)

        report, retire = [], set()
        for trend_id, group in members.items():
            centre = _mean_embedding([vectors[s.id] for s in group])
            share = sum(_cosine(vectors[s.id], centre) >= bar for s in group) / len(group)
            if share < COHERENT_SHARE:
                retire.add(trend_id)
            report.append({"trend": trends[trend_id].name, "signals": len(group), "on_topic_share": round(share, 2), "retire": trend_id in retire})
        report.sort(key=lambda r: -r["signals"])
        released = sum(len(members[t]) for t in retire)
        summary = {"apply": apply, "signals": len(signals), "trends_checked": len(report), "trends_retired": len(retire), "signals_released": released, "trends": report}
        if not apply:
            return summary

        for s in signals:
            s.embedding = vectors[s.id]
            if s.trend_id in retire:
                s.trend_id = None
        await db.flush()
        for trend_id in members:
            trend = trends[trend_id]
            await _recompute_trend_stats(db, trend)
            if trend_id in retire:
                trend.status = "merged"
                trend.attributes = {**(trend.attributes or {}), **REGROUPED_NOTE}
        await db.commit()
    summary.update(await _drop_retired_trends_from_clients())
    logger.info("trend regroup: %d signals re-embedded, %d trends retired, %d signals released", len(signals), len(retire), released)
    return summary


@celery_app.task(name="app.tasks.trend_cleanup.retire_previous_market_trends_task")
def retire_previous_market_trends_task(apply: bool = False, since: str | None = None) -> dict:
    return asyncio.run(retire_previous_market_trends(apply, since))


@track_job("retire_previous_market_trends")
async def retire_previous_market_trends(apply: bool = False, since: str | None = None) -> dict:
    """Run once when the server's market changes (settings.market): every live trend that got no signal since `since` (ISO time,
    default now) was built from the previous market's data, so it is retired (status "merged", the market switch noted on it) and
    every client's mappings and active opportunities on it go, as in the regroup. Its signals stay attached to it, so they are never
    grouped again. Dry run unless `apply`: the result lists every trend it would retire. Undo: set status back to "validated" on the
    trends whose attributes carry the note."""
    cutoff = datetime.fromisoformat(since) if since else datetime.now(timezone.utc)
    note = {"retired": f"built from the previous market's data before the switch to {settings.market} on {cutoff.date().isoformat()}"}
    async with fresh_worker_session() as db:
        newest = select(RawSignal.trend_id, func.max(RawSignal.ingested_at).label("at")).group_by(RawSignal.trend_id).subquery()
        rows = (await db.execute(
            select(Trend, newest.c.at).outerjoin(newest, newest.c.trend_id == Trend.id).where(Trend.status != "merged")
        )).all()
        retire = [t for t, at in rows if at is None or at < cutoff]
        summary = {"apply": apply, "market": settings.market, "since": cutoff.isoformat(), "trends_live": len(rows), "trends_retired": len(retire),
                   "trends": sorted((t.name for t in retire), key=str.lower)}
        if not apply:
            return summary
        for trend in retire:
            trend.status = "merged"
            trend.attributes = {**(trend.attributes or {}), **note}
        await db.commit()
    summary.update(await _drop_retired_trends_from_clients())
    logger.info("market switch to %s: %d of %d trends retired", settings.market, len(retire), len(rows))
    return summary


async def _drop_retired_trends_from_clients() -> dict:
    """Retiring a trend alone left it on every client's screens: its product mappings kept the opportunity "matched". Remove the
    mappings to every retired trend and expire the active opportunities built on them (the clients' own decisions stay)."""
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    mappings = opportunities = 0
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            retired = select(Trend.id).where(Trend.status == "merged")
            mappings += (await db.execute(delete(TrendProductMapping).where(TrendProductMapping.organization_id == org_id, TrendProductMapping.trend_id.in_(retired)))).rowcount or 0
            opportunities += (await db.execute(
                update(Opportunity).where(Opportunity.organization_id == org_id, Opportunity.status == "active", Opportunity.trend_id.in_(retired)).values(status=EXPIRED)
            )).rowcount or 0
            await db.commit()
    return {"mappings_removed": mappings, "opportunities_expired": opportunities}
