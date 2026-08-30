"""Celery tasks: the Sprint 3-4 ingestion/detection pipeline (§12-14).

Pipeline order is ingest -> detect_trends -> classify_trends ->
dedup_trends — note this puts classification BEFORE dedup, even though
the sprint plan's own bullet list orders them dedup-then-classify. That
ordering is deliberate, not an oversight: BR-002's auto-merge bar is
">=0.90 similarity AND matching category" (see dedup_trends' docstring),
so dedup literally cannot evaluate the category half of its own rule
before classify_trends has run. Running dedup first would mean every
merge candidate starts life queued for review under "awaiting_
classification" and only gets a real answer on the *next* pipeline run —
correct eventually, but a whole cycle slower for no reason.

Every task here follows two patterns established in app/tasks/catalog.py:
fresh_worker_session() (never app.db's shared engine — see its docstring)
and get_llm_client() looked up inside each item's own try/except, not once
outside the loop, so a missing ANTHROPIC_API_KEY degrades one item rather
than crashing the whole job.
"""

from __future__ import annotations

import asyncio

import numpy as np
from sqlalchemy import select, update

from app.config import settings
from app.db import fresh_worker_session
from app.ingestion.seed_list import ingest_seed_signals
from app.llm import CATEGORY_TAXONOMY, TREND_TYPE_TAXONOMY, get_llm_client
from app.models import RawSignal, Trend, TrendMergeQueue
from app.worker import celery_app


def _cosine(a, b) -> float:
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 0 else 0.0


def _mean_embedding(vectors: list) -> list[float]:
    stacked = np.stack([np.asarray(v, dtype=np.float32) for v in vectors])
    mean = stacked.mean(axis=0)
    # bge-small's embeddings are unit-normalized, but the mean of several
    # unit vectors isn't itself unit length — re-normalize so a centroid
    # compares on the same footing as any other embedding via plain cosine.
    norm = float(np.linalg.norm(mean))
    return (mean / norm).tolist() if norm > 0 else mean.tolist()


# --- ingest --------------------------------------------------------------


@celery_app.task(name="app.tasks.detection.ingest_seed_signals_task")
def ingest_seed_signals_task() -> dict:
    return asyncio.run(_ingest())


async def _ingest() -> dict:
    async with fresh_worker_session() as db:
        return await ingest_seed_signals(db)


# --- detect_trends ---------------------------------------------------------


@celery_app.task(name="app.tasks.detection.detect_trends_task")
def detect_trends_task() -> dict:
    return asyncio.run(_detect_trends())


async def _detect_trends() -> dict:
    """Clustering + promotion (§12-13, BR-001). Two phases, in this order,
    so re-running this job is idempotent and incremental rather than
    reclustering the whole corpus from scratch every time:

    Phase A — try to attach each not-yet-clustered signal to an existing
    'active' trend, if it's close enough to that trend's centroid. Signals
    already on a trend are never touched again here.

    Phase B — whatever's left over gets greedily clustered among itself.
    A cluster is promoted to a new Trend only once it clears BOTH
    settings.trend_min_sources and settings.trend_min_signals; clusters
    that don't clear the bar stay unclustered (trend_id still null) so a
    future run can pick them back up once more signals arrive for them —
    this is exactly what makes "creates exactly one Trend" (the exit
    criteria) hold even across many job runs, not just within one.
    """
    async with fresh_worker_session() as db:
        eligible = (
            (
                await db.execute(
                    select(RawSignal).where(
                        RawSignal.trend_id.is_(None),
                        RawSignal.is_spam.is_(False),
                        RawSignal.embedding.is_not(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        active_trends = (
            (await db.execute(select(Trend).where(Trend.status == "active", Trend.centroid_embedding.is_not(None))))
            .scalars()
            .all()
        )

        # --- Phase A: attach to an existing trend if close enough ---------
        assigned_to_existing = 0
        affected_trends: dict = {}  # trend.id -> Trend, for the recompute pass below
        remaining: list[RawSignal] = []
        for signal in eligible:
            best_trend, best_sim = None, -1.0
            for trend in active_trends:
                sim = _cosine(signal.embedding, trend.centroid_embedding)
                if sim > best_sim:
                    best_trend, best_sim = trend, sim
            if best_trend is not None and best_sim >= settings.trend_cluster_similarity_threshold:
                signal.trend_id = best_trend.id
                affected_trends[best_trend.id] = best_trend
                assigned_to_existing += 1
            else:
                remaining.append(signal)

        if affected_trends:
            await db.flush()
            for trend in affected_trends.values():
                await _recompute_trend_stats(db, trend)

        # --- Phase B: greedily cluster whatever's left over ----------------
        clusters: list[list[RawSignal]] = []
        for signal in remaining:
            placed = False
            for cluster in clusters:
                centroid = _mean_embedding([s.embedding for s in cluster])
                if _cosine(signal.embedding, centroid) >= settings.trend_cluster_similarity_threshold:
                    cluster.append(signal)
                    placed = True
                    break
            if not placed:
                clusters.append([signal])

        # --- Phase C: promote clusters that clear MIN_SOURCES/MIN_SIGNALS --
        promoted = 0
        promoted_signal_count = 0
        for cluster in clusters:
            distinct_sources = {s.source for s in cluster}
            if len(distinct_sources) < settings.trend_min_sources or len(cluster) < settings.trend_min_signals:
                continue
            centroid = _mean_embedding([s.embedding for s in cluster])
            # Representative name: whichever member sits closest to the
            # cluster's own centroid — cosmetic only (app/models.py).
            representative = max(cluster, key=lambda s: _cosine(s.embedding, centroid))
            trend = Trend(
                name=representative.raw_text[:200],
                centroid_embedding=centroid,
                source_count=len(distinct_sources),
                signal_count=len(cluster),
            )
            db.add(trend)
            await db.flush()  # assigns trend.id
            for s in cluster:
                s.trend_id = trend.id
            promoted += 1
            promoted_signal_count += len(cluster)

        await db.commit()
        return {
            "assigned_to_existing": assigned_to_existing,
            "promoted": promoted,
            "still_unclustered": sum(len(c) for c in clusters) - promoted_signal_count,
        }


async def _recompute_trend_stats(db, trend: Trend) -> None:
    """Re-fetches every member signal on every call — fine at MVP scale
    (a handful of active trends, each with at most a few hundred signals),
    not something that should survive unmodified into a 500-org/5000-trend
    load test (Sprint 10's NFR pass) without revisiting.
    """
    members = (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend.id))).scalars().all()
    trend.signal_count = len(members)
    trend.source_count = len({m.source for m in members})
    trend.centroid_embedding = _mean_embedding([m.embedding for m in members])


# --- classify_trends ---------------------------------------------------------


@celery_app.task(name="app.tasks.detection.classify_trends_task")
def classify_trends_task() -> dict:
    return asyncio.run(_classify_trends())


async def _classify_trends() -> dict:
    """§14 — trend_type (single label) and category (multi-label, same
    taxonomy products use — see app/llm.py). Only touches trends that
    haven't been classified yet, so re-running this is a no-op for
    anything already labeled.
    """
    async with fresh_worker_session() as db:
        trends = (
            (await db.execute(select(Trend).where(Trend.status == "active", Trend.trend_type.is_(None))))
            .scalars()
            .all()
        )
        classified, failed = 0, 0
        for trend in trends:
            try:
                trend_types = await get_llm_client().classify(
                    trend.name, TREND_TYPE_TAXONOMY, multi_label=False, max_labels=1
                )
                categories = await get_llm_client().classify(trend.name, CATEGORY_TAXONOMY, multi_label=True)
                trend.trend_type = trend_types[0] if trend_types else None
                trend.category = categories or None
                classified += 1
            except Exception:  # noqa: BLE001 — a missing/failing LLM call leaves this trend
                # unclassified, not the whole job broken; see module docstring.
                failed += 1
        await db.commit()
        return {"classified": classified, "failed": failed}


# --- dedup_trends ------------------------------------------------------------


@celery_app.task(name="app.tasks.detection.dedup_trends_task")
def dedup_trends_task() -> dict:
    return asyncio.run(_dedup_trends())


async def _dedup_trends() -> dict:
    """Canonicalization + merge/review queue (§13, BR-002).

    Why this is a separate periodic job rather than something detect_trends
    catches at cluster time: two trends only ever reach >=0.90 similarity
    to each other *after* detect_trends has already had every chance to
    unify them at cluster time (settings.trend_cluster_similarity_threshold
    is lower, 0.80, than the auto-merge bar) — so by construction, two
    trends can't organically end up needing a merge except through centroid
    drift: each accumulates more signals over separate job runs, and their
    centroids happen to converge later. Catching that requires periodically
    re-comparing already-promoted trends against each other, which is
    exactly this job's whole job.

    Auto-merge requires BOTH >=trend_auto_merge_similarity_threshold
    AND overlapping category (BR-002) — matching category is only
    knowable after classify_trends has run, hence this pipeline's order
    (see module docstring). Anything that clears the lower review
    threshold but not the full bar goes to trend_merge_queue instead of
    being silently dropped.
    """
    async with fresh_worker_session() as db:
        trends = (
            (await db.execute(select(Trend).where(Trend.status == "active", Trend.centroid_embedding.is_not(None))))
            .scalars()
            .all()
        )

        auto_merged, queued = 0, 0
        for i, trend_a in enumerate(trends):
            if trend_a.status != "active":
                continue  # merged away earlier in this same pass
            for trend_b in trends[i + 1 :]:
                if trend_b.status != "active":
                    continue

                similarity = _cosine(trend_a.centroid_embedding, trend_b.centroid_embedding)
                if similarity < settings.trend_merge_review_similarity_threshold:
                    continue

                both_classified = trend_a.trend_type is not None and trend_b.trend_type is not None
                categories_overlap = bool(set(trend_a.category or []) & set(trend_b.category or []))
                meets_similarity_bar = similarity >= settings.trend_auto_merge_similarity_threshold

                if meets_similarity_bar and both_classified and categories_overlap:
                    survivor, absorbed = (
                        (trend_a, trend_b) if trend_a.signal_count >= trend_b.signal_count else (trend_b, trend_a)
                    )
                    await _merge_trends(db, survivor=survivor, absorbed=absorbed)
                    auto_merged += 1
                else:
                    if not both_classified:
                        reason = "awaiting_classification"
                    elif meets_similarity_bar:
                        reason = "category_mismatch"
                    else:
                        reason = "below_auto_merge_threshold"
                    db.add(
                        TrendMergeQueue(
                            trend_id=trend_a.id,
                            candidate_trend_id=trend_b.id,
                            similarity=similarity,
                            reason=reason,
                        )
                    )
                    queued += 1

        await db.commit()
        return {"auto_merged": auto_merged, "queued_for_review": queued}


async def _merge_trends(db, survivor: Trend, absorbed: Trend) -> None:
    """'Unioned evidence' (exit criteria): every signal the absorbed trend
    owned now belongs to the survivor — nothing is discarded, only
    re-pointed. `absorbed` keeps its row (status='merged',
    merged_into_id=survivor.id) as an audit trail rather than being deleted.
    """
    await db.execute(update(RawSignal).where(RawSignal.trend_id == absorbed.id).values(trend_id=survivor.id))
    absorbed.status = "merged"
    absorbed.merged_into_id = survivor.id
    await db.flush()
    await _recompute_trend_stats(db, survivor)


# --- orchestrator ------------------------------------------------------------


@celery_app.task(name="app.tasks.detection.run_ingestion_pipeline")
def run_ingestion_pipeline() -> dict:
    """Convenience entrypoint for a scheduled run (Celery beat, once that's
    configured) or a manual trigger: ingest -> detect -> classify -> dedup,
    in that order — see module docstring for why classify precedes dedup.
    """
    return {
        "ingest": ingest_seed_signals_task.run(),
        "detect": detect_trends_task.run(),
        "classify": classify_trends_task.run(),
        "dedup": dedup_trends_task.run(),
    }
