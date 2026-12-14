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

Retrofitted against a side-by-side read of §12-14 as actually written
(migration 0008), not just the sprint plan's bullet summary: new trends
promote to status='unvalidated' (not 'active' — every status filter here
checks `!= "merged"` rather than `== "active"`, so both today's
'unvalidated' and a possible future 'validated' remain eligible without
another retrofit); detect_trends canonicalizes each promoted cluster's
name and records every other phrasing as a TrendAlias (§13 steps 1-2);
signal engagement is ingested and summed — never averaged — into
Trend.total_engagement on every membership change (§13's explicit merge
rule); classify_trends treats both trend_type and category as multi-label
and flags low self-reported confidence for review (§14); dedup_trends
keeps the OLDER trend as canonical on merge, not whichever side happens
to have more signals ("keep older as canonical" is the spec's own words).
"""

from __future__ import annotations

import asyncio

import numpy as np
from sqlalchemy import select, update

from app.category_classifier import classify_category_by_embedding
from app.config import settings
from app.db import fresh_worker_session
from app.ingestion.seed_list import ingest_seed_signals
from app.ingestion.sources import distinct_source_families
from app.jobs import track_job
from app.llm import CATEGORY_TAXONOMY, TREND_TYPE_TAXONOMY, get_llm_client
from app.models import RawSignal, Trend, TrendAlias, TrendMergeQueue
from app.tasks.staged_ingestion import ingest_staged_signals
from app.worker import celery_app

# trend_type has no spec'd cap (only category is capped at 3) — 2 is an
# inferred, documented default, not a number pulled from §14.
_TREND_TYPE_MAX_LABELS = 2

# A trend's name is what a client reads first. Production held names that were a signal's text as written ("Instagram post: Thank
# you! We sincerely appreciate...", '"learn golang" is a rising search query related to...') until they were retired on 2026-10-13:
# the name fell back to the raw text whenever canonicalize failed. The readiness report (2026-10-25, M1) asked for a check.
TREND_NAME_MAX_WORDS = 6
_NAME_RETRY_HINT = "\n\n(Answer with 2 to 6 words that name the product or topic only. Never repeat or quote the post.)"


def usable_trend_name(name: str | None) -> bool:
    """1 to TREND_NAME_MAX_WORDS words, and nothing that marks a copied post: no "Label:" prefix, no quotes, no subreddit."""
    text = (name or "").strip()
    return bool(text) and len(text.split()) <= TREND_NAME_MAX_WORDS and ":" not in text and '"' not in text and not text.lower().startswith("r/")


async def trend_name(raw_text: str) -> str | None:
    """The model's title for a cluster, asked once more with a hint when the first answer is not usable; None when there is still no
    usable title (or the model is unavailable). The caller then leaves the cluster unpromoted, to be named on a later run, rather than
    showing clients a copied post."""
    for prompt in (raw_text, raw_text + _NAME_RETRY_HINT):
        try:
            name = (await get_llm_client().canonicalize(prompt) or "").strip()
        except Exception:  # noqa: BLE001 — the model failed or its daily limit is reached: asking again would fail the same way
            return None
        if usable_trend_name(name):
            return name
    return None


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


def _unit_rows(matrix: np.ndarray) -> np.ndarray:
    """Each row scaled to length 1, so a dot product is the cosine; a zero row stays zero and so matches nothing (as _cosine)."""
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return np.divide(matrix, norms, out=np.zeros_like(matrix), where=norms > 0)


def _matrix(vectors: list) -> np.ndarray:
    return np.asarray([np.asarray(v, dtype=np.float64) for v in vectors]).reshape(len(vectors), -1)


def _nearest_trend(signals: list, centroids: list, threshold: float) -> list[int | None]:
    """Per signal, the index of its most similar centroid (the first one on a tie) when that clears `threshold`, else None."""
    if not signals or not centroids:
        return [None] * len(signals)
    sims = _unit_rows(_matrix(signals)) @ _unit_rows(_matrix(centroids)).T
    best = sims.argmax(axis=1)
    return [int(b) if sims[i, b] >= threshold else None for i, b in enumerate(best)]


def _greedy_clusters(signals: list, threshold: float) -> list[list[int]]:
    """First fit: each signal joins the first cluster whose centroid (its members' mean, normalised) it matches, else starts
    one. Clusters keep a running sum, so a centroid is updated in place instead of rebuilt from all its members per comparison."""
    if not signals:
        return []
    raw = _matrix(signals)
    unit = _unit_rows(raw)
    sums, centres, members = np.zeros_like(raw), np.zeros_like(raw), []
    for i in range(len(raw)):
        hits = np.flatnonzero(centres[:len(members)] @ unit[i] >= threshold)
        k = int(hits[0]) if hits.size else len(members)
        if k == len(members):
            members.append([])
        members[k].append(i)
        sums[k] += raw[i]
        centres[k] = _unit_rows(sums[k:k + 1])[0]
    return members


# --- ingest --------------------------------------------------------------


@celery_app.task(name="app.tasks.detection.ingest_seed_signals_task")
def ingest_seed_signals_task() -> dict:
    return asyncio.run(_ingest())


@track_job("ingest_signals")
async def _ingest() -> dict:
    """§32's "ingest_signals" is one job per source adapter — kept as one
    combined task here (matching this codebase's existing convention).
    seed_list still fetches directly (it's hand-curated content living in
    this app's own code, not an external source). google_trends/reddit/
    web_scraping no longer do: as of the ingestion-engine split, this app
    doesn't hold Reddit credentials or know how to reach Google Trends at
    all — ingest_staged_signals() just picks up whatever the separate
    apps/ingestion-engine/ service has already staged (migration 0017)
    and runs it through the same app/ingestion/common.py logic every
    other source uses.
    """
    async with fresh_worker_session() as db:
        seed_list_result = await ingest_seed_signals(db)
    async with fresh_worker_session() as db:
        staged_result = await ingest_staged_signals(db)
    return {
        "seed_list": seed_list_result,
        **staged_result,
    }


# --- detect_trends ---------------------------------------------------------


@celery_app.task(name="app.tasks.detection.detect_trends_task")
def detect_trends_task() -> dict:
    return asyncio.run(_detect_trends())


@track_job("detect_trends")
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
            (
                await db.execute(
                    select(Trend).where(Trend.status != "merged", Trend.centroid_embedding.is_not(None))
                )
            )
            .scalars()
            .all()
        )

        # --- Phase A: attach to an existing trend if close enough ---------
        assigned_to_existing = 0
        affected_trends: dict = {}  # trend.id -> Trend, for the recompute pass below
        remaining: list[RawSignal] = []
        threshold = settings.trend_cluster_similarity_threshold
        nearest = _nearest_trend([s.embedding for s in eligible], [t.centroid_embedding for t in active_trends], threshold)
        for signal, k in zip(eligible, nearest):
            if k is None:
                remaining.append(signal)
                continue
            signal.trend_id = active_trends[k].id
            affected_trends[active_trends[k].id] = active_trends[k]
            assigned_to_existing += 1

        if affected_trends:
            await db.flush()
            for trend in affected_trends.values():
                await _recompute_trend_stats(db, trend)

        # --- Phase B: greedily cluster whatever's left over ----------------
        clusters = [[remaining[i] for i in c] for c in _greedy_clusters([s.embedding for s in remaining], threshold)]

        # --- Phase C: promote clusters that clear MIN_SOURCES/MIN_SIGNALS --
        promoted = 0
        promoted_signal_count = 0
        unnamed = 0  # clusters left for a later run: no usable name (trend_name)
        for cluster in clusters:
            # Families, not connector names — see SOURCE_FAMILIES.
            distinct_sources = distinct_source_families(s.source for s in cluster)
            if len(distinct_sources) < settings.trend_min_sources or len(cluster) < settings.trend_min_signals:
                continue
            centroid = _mean_embedding([s.embedding for s in cluster])
            # Representative name: whichever member sits closest to the
            # cluster's own centroid.
            representative = max(cluster, key=lambda s: _cosine(s.embedding, centroid))

            # §13 step 1 — canonicalize before this becomes the trend's name. With no usable title (trend_name) the cluster
            # is not promoted this run: its signals stay unclustered and are tried again next run, instead of becoming a trend
            # named after a copied post (which is what the old fallback to the raw text produced).
            name = await trend_name(representative.raw_text)
            if name is None:
                unnamed += 1
                continue

            trend = Trend(
                name=name,
                centroid_embedding=centroid,
                source_count=len(distinct_sources),
                signal_count=len(cluster),
                total_engagement=sum(s.engagement or 0 for s in cluster),
            )
            db.add(trend)
            await db.flush()  # assigns trend.id
            for s in cluster:
                s.trend_id = trend.id

            # §13 step 2 — every distinct phrasing in the cluster that
            # isn't literally the canonical name becomes an alias, not just
            # the one representative signal that seeded the name.
            for alias_text in {s.raw_text for s in cluster} - {name}:
                db.add(TrendAlias(trend_id=trend.id, alias_text=alias_text))

            promoted += 1
            promoted_signal_count += len(cluster)

        await db.commit()
        return {
            "assigned_to_existing": assigned_to_existing,
            "promoted": promoted,
            "still_unclustered": sum(len(c) for c in clusters) - promoted_signal_count,
            "unnamed": unnamed,
        }


async def _recompute_trend_stats(db, trend: Trend) -> None:
    """Re-fetches every member signal on every call — fine at MVP scale
    (a handful of active trends, each with at most a few hundred signals),
    not something that should survive unmodified into a 500-org/5000-trend
    load test (Sprint 10's NFR pass) without revisiting.
    """
    members = (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend.id))).scalars().all()
    if not members:  # every signal was detached (spam cleanup): nothing to average
        trend.signal_count = trend.source_count = trend.total_engagement = 0
        trend.centroid_embedding = None
        return
    trend.signal_count = len(members)
    trend.source_count = len(distinct_source_families(m.source for m in members))
    embedded = [m.embedding for m in members if m.embedding is not None]  # a member without a vector must not make the centroid NaN
    trend.centroid_embedding = _mean_embedding(embedded) if embedded else None
    # §13's explicit merge rule: sum, don't average — averaging a viral
    # cluster into a quiet one dilutes the true velocity signal.
    trend.total_engagement = sum(m.engagement or 0 for m in members)


# --- classify_trends ---------------------------------------------------------


@celery_app.task(name="app.tasks.detection.classify_trends_task")
def classify_trends_task() -> dict:
    return asyncio.run(_classify_trends())


@track_job("classify_trends")
async def _classify_trends() -> dict:
    """§14 — trend_type and category, BOTH multi-label per spec ("not
    exclusive of Gen Z but not limited to it" = multi-select, same as
    category). Only touches trends that haven't been classified yet, so
    re-running this is a no-op for anything already labeled.

    Confidence is the lower of the two axes' self-reported scores — if
    either the type or the category call is unsure, the whole
    classification is conservatively flagged, not just the unsure half
    (app/models.py has no per-axis confidence column, only one for the
    trend as a whole).

    The two axes are attempted independently (separate try/except), not
    as one combined call: trend_type has no programmatic fallback (see
    app/category_classifier.py's module docstring on why), but category
    does — an LLM outage that blocks trend_type entirely must not also
    block category from getting the fallback's strictly-better-than-
    nothing answer. See classify_category_by_embedding's own docstring
    for why that fallback's confidence forces classification_needs_review
    regardless of the number it computes.
    """
    async with fresh_worker_session() as db:
        trends = (
            (await db.execute(select(Trend).where(Trend.status != "merged", Trend.trend_type.is_(None))))
            .scalars()
            .all()
        )
        classified, failed = 0, 0
        for trend in trends:
            trend_type_result = None
            try:
                trend_type_result = await get_llm_client().classify(
                    trend.name, TREND_TYPE_TAXONOMY, multi_label=True, max_labels=_TREND_TYPE_MAX_LABELS
                )
            except Exception:  # noqa: BLE001 — no programmatic fallback for trend_type; see docstring
                pass

            category_result = None
            category_is_fallback = False
            try:
                category_result = await get_llm_client().classify(trend.name, CATEGORY_TAXONOMY, multi_label=True)
            except Exception:  # noqa: BLE001
                if trend.centroid_embedding is not None:
                    category_result = await classify_category_by_embedding(trend.centroid_embedding)
                    category_is_fallback = True

            if trend_type_result is None and category_result is None:
                failed += 1
                continue

            if trend_type_result is not None:
                trend.trend_type = trend_type_result.labels or None
            if category_result is not None:
                trend.category = category_result.labels or None

            confidences = [r.confidence for r in (trend_type_result, category_result) if r is not None]
            confidence = min(confidences)
            trend.classification_confidence = confidence
            trend.classification_needs_review = (
                category_is_fallback or confidence < settings.trend_classification_confidence_review_threshold
            )
            classified += 1
        await db.commit()
        return {"classified": classified, "failed": failed}


# --- dedup_trends ------------------------------------------------------------


@celery_app.task(name="app.tasks.detection.dedup_trends_task")
def dedup_trends_task() -> dict:
    return asyncio.run(_dedup_trends())


@track_job("dedup_trends")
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
            (
                await db.execute(
                    select(Trend).where(Trend.status != "merged", Trend.centroid_embedding.is_not(None))
                )
            )
            .scalars()
            .all()
        )

        # One queue row per pair, ever (migration 0117's unique index): a pending pair waits for an admin, a decided one stays decided.
        queued_pairs = {frozenset(p) for p in (await db.execute(select(TrendMergeQueue.trend_id, TrendMergeQueue.candidate_trend_id))).all()}
        auto_merged, queued = 0, 0
        for i, trend_a in enumerate(trends):
            if trend_a.status == "merged":
                continue  # merged away earlier in this same pass
            for trend_b in trends[i + 1 :]:
                if trend_b.status == "merged":
                    continue

                similarity = _cosine(trend_a.centroid_embedding, trend_b.centroid_embedding)
                if similarity < settings.trend_merge_review_similarity_threshold:
                    continue

                both_classified = trend_a.trend_type is not None and trend_b.trend_type is not None
                categories_overlap = bool(set(trend_a.category or []) & set(trend_b.category or []))
                meets_similarity_bar = similarity >= settings.trend_auto_merge_similarity_threshold

                if meets_similarity_bar and both_classified and categories_overlap:
                    # §13's explicit merge rule: "keep older as canonical"
                    # — first_detected_at isn't its own column (created_at
                    # serves the same purpose, since it's never touched
                    # after insert), not whichever side has more signals.
                    survivor, absorbed = (
                        (trend_a, trend_b) if trend_a.created_at <= trend_b.created_at else (trend_b, trend_a)
                    )
                    await _merge_trends(db, survivor=survivor, absorbed=absorbed)
                    auto_merged += 1
                elif frozenset((trend_a.id, trend_b.id)) not in queued_pairs:
                    queued_pairs.add(frozenset((trend_a.id, trend_b.id)))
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

        # §24's worked example, Step 3: trends that clear a dedup pass
        # without being merged away move UNVALIDATED -> VALIDATED — a gap
        # from the original Sprint 3-4 build (status only ever had
        # 'unvalidated'/'merged'), closed here since dedup_trends is
        # exactly the job that does this checking. A trend queued for
        # review (borderline duplicate) still validates: being flagged
        # for a human to double-check isn't the same as being wrong,
        # same relationship as classification_needs_review to the trend's
        # own type/category labels elsewhere in this file.
        validated = 0
        for trend in trends:
            if trend.status == "unvalidated":
                trend.status = "validated"
                validated += 1

        await db.commit()
    if auto_merged:  # merged trends are never rescored: their clients' cards would freeze on screen
        await drop_merged_trends_from_clients()
    return {"auto_merged": auto_merged, "queued_for_review": queued, "validated": validated}


async def drop_merged_trends_from_clients() -> dict:
    """After a merge commits: the absorbed trend's product mappings go and its active opportunities expire, for every client."""
    from app.tasks.trend_cleanup import _drop_retired_trends_from_clients  # trend_cleanup imports this module

    return await _drop_retired_trends_from_clients()


async def _merge_trends(db, survivor: Trend, absorbed: Trend) -> None:
    """'Unioned evidence' (exit criteria): every signal the absorbed trend
    owned now belongs to the survivor — nothing is discarded, only
    re-pointed. `absorbed` keeps its row (status='merged',
    merged_into_id=survivor.id) as an audit trail rather than being deleted.

    The absorbed trend's own name and every alias it had accumulated move
    to the survivor's aliases too (§13 step 2) — a merge shouldn't lose the
    wording history either, only the row's independent existence.
    total_engagement is picked up by _recompute_trend_stats() below, which
    sums it from the (now fully re-pointed) member signals rather than
    naively adding survivor.total_engagement + absorbed.total_engagement —
    the latter would double-count anything phase A had already attached to
    the survivor from a shared source.
    """
    await db.execute(update(RawSignal).where(RawSignal.trend_id == absorbed.id).values(trend_id=survivor.id))

    absorbed_aliases = (
        (await db.execute(select(TrendAlias).where(TrendAlias.trend_id == absorbed.id))).scalars().all()
    )
    existing_alias_texts = {
        a.alias_text
        for a in (await db.execute(select(TrendAlias).where(TrendAlias.trend_id == survivor.id))).scalars().all()
    }
    for alias_text in {absorbed.name, *(a.alias_text for a in absorbed_aliases)} - existing_alias_texts - {
        survivor.name
    }:
        db.add(TrendAlias(trend_id=survivor.id, alias_text=alias_text))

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
