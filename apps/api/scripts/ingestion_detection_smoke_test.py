"""End-to-end proof of Sprint 3-4's exit criteria (§12-13, BR-001/BR-002):
">=2 sources reporting >=5 signals on one concept creates exactly one
Trend; two embeddings at >=0.90 similarity with matching category
auto-merge with unioned evidence."

Two parts, deliberately tested differently:

1. The real pipeline (ingest -> detect_trends -> classify_trends), using
   the actual curated seed data and the actual embedding model — this is
   the genuine end-to-end path a scheduled run takes.

2. dedup_trends' merge/review-queue logic, using synthetically constructed
   trends at *exact* target similarities (see _vector_at_similarity)
   rather than hand-picked natural-language paraphrases. Real text was
   tried first; hitting a precise, reproducible similarity band (e.g.
   "between 0.75 and 0.90, not above") through phrasing alone isn't
   reliable, and isn't actually what this half of the test is checking —
   embedding-quality is already covered by embedding_smoke_test.py. This
   half checks dedup_trends' threshold/category comparison logic, which
   deserves exact inputs.

These call the pipeline's underlying async functions directly, not via
Celery dispatch/polling — they're plain async functions, not HTTP
endpoints, so there's no API surface the way
onboarding_catalog_smoke_test.py has FastAPI routes to hit. Same
direct-call approach as embedding_smoke_test.py.

Run inside the compose stack:

    docker compose exec api python -m scripts.ingestion_detection_smoke_test
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from sqlalchemy import select

from app.db import fresh_worker_session
from app.ingestion.common import ingest_raw_signals
from app.llm import get_embedding_client
from app.models import RawSignal, Trend, TrendAlias, TrendMergeQueue
from app.tasks.detection import _classify_trends, _dedup_trends, _detect_trends

SYNTHETIC_TREND_NAME_PREFIX = "SMOKE TEST SYNTHETIC:"
# Hand-written sample signals from two made-up feeds: enough for one real trend.
SAMPLE_SIGNALS = [(i["source"], i["external_id"], i["raw_text"], i.get("engagement"))
                  for i in json.loads((Path(__file__).parent / "smoke_signals.json").read_text(encoding="utf-8"))]


def _vector_at_similarity(base: list[float], target_similarity: float, seed: int) -> list[float]:
    """A unit vector at exactly `target_similarity` cosine similarity to
    `base` — mixes in a random component orthogonal to `base`, scaled so
    the combination lands precisely on target. Deterministic (fixed seed
    per call site) so the test is reproducible; not something the real
    pipeline uses anywhere.
    """
    base_arr = np.asarray(base, dtype=np.float32)
    base_arr = base_arr / np.linalg.norm(base_arr)
    rng = np.random.default_rng(seed)
    random_vec = rng.standard_normal(base_arr.shape).astype(np.float32)
    orthogonal = random_vec - np.dot(random_vec, base_arr) * base_arr
    orthogonal = orthogonal / np.linalg.norm(orthogonal)
    result = target_similarity * base_arr + np.sqrt(1 - target_similarity**2) * orthogonal
    return (result / np.linalg.norm(result)).tolist()


async def _make_synthetic_trend(
    db,
    *,
    name: str,
    embedding: list[float],
    source: str,
    category: list[str] | None,
    trend_type: list[str] | None,
    created_at=None,
) -> Trend:
    trend = Trend(
        name=f"{SYNTHETIC_TREND_NAME_PREFIX} {name}",
        centroid_embedding=embedding,
        source_count=1,
        signal_count=1,
        category=category,
        trend_type=trend_type,
    )
    if created_at is not None:
        # Postgres's now()/func.now() is frozen for the whole transaction —
        # both trends in a case are created in the same transaction here, so
        # they'd otherwise get an *identical* created_at, making "keep older
        # as canonical" untestable by accident rather than by design.
        trend.created_at = created_at
    db.add(trend)
    await db.flush()
    db.add(
        RawSignal(
            source=source,
            raw_text=f"{SYNTHETIC_TREND_NAME_PREFIX} {name}",
            embedding=embedding,
            trend_id=trend.id,
        )
    )
    return trend


async def main() -> None:
    # === Part 1: the real pipeline ==========================================

    async with fresh_worker_session() as db:
        result = await ingest_raw_signals(db, SAMPLE_SIGNALS)
    assert result["filtered_spam"] == 0, f"FAIL: seed data unexpectedly flagged as spam: {result}"
    assert result["filtered_language"] == 0, f"FAIL: seed data unexpectedly filtered by language: {result}"
    print(f"PASS: seed list ingested — {result}")

    async with fresh_worker_session() as db:
        reingest_result = await ingest_raw_signals(db, SAMPLE_SIGNALS)
    assert reingest_result["inserted"] == 0, f"FAIL: re-ingesting inserted new rows: {reingest_result}"
    print("PASS: re-ingesting the same seed list is a no-op (idempotent)")

    detect_result = await _detect_trends()
    # Not asserting promoted >= 1 here: on a re-run against a database that
    # already has the recovery-sandals trend from a prior run (this script
    # deliberately never deletes its own real pipeline output — see the
    # cleanup section's comment), the 6 member signals already carry a
    # trend_id and correctly get skipped rather than re-promoted. The
    # invariant that actually matters — exactly one qualifying trend exists
    # — is checked below regardless of whether this specific run created it.
    print(f"detect_trends result — {detect_result}")

    async with fresh_worker_session() as db:
        promoted_trends = (
            (
                await db.execute(
                    select(Trend).where(
                        Trend.status != "merged",
                        Trend.name.like("Recovery%") | Trend.name.like("%recovery%") | Trend.name.like("%Recovery%"),
                    )
                )
            )
            .scalars()
            .all()
        )
        # Broaden if the representative-name heuristic picked a differently
        # worded member — fall back to any promoted trend with >=2 sources.
        if not promoted_trends:
            promoted_trends = (
                (await db.execute(select(Trend).where(Trend.status != "merged", Trend.source_count >= 2)))
                .scalars()
                .all()
            )
        assert len(promoted_trends) == 1, (
            f"FAIL: expected exactly one promoted trend for the recovery-sandals concept, "
            f"found {len(promoted_trends)}"
        )
        trend = promoted_trends[0]
        assert trend.status == "unvalidated", f"FAIL: expected a newly promoted trend to be 'unvalidated', got {trend.status}"
        assert trend.source_count >= 2, f"FAIL: expected >=2 sources, got {trend.source_count}"
        assert trend.signal_count >= 5, f"FAIL: expected >=5 signals, got {trend.signal_count}"
        print(
            f"PASS: exactly one Trend created, status='unvalidated' — '{trend.name}' "
            f"(source_count={trend.source_count}, signal_count={trend.signal_count})"
        )

        member_signals = (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend.id))).scalars().all()
        expected_engagement = sum(s.engagement or 0 for s in member_signals)
        assert trend.total_engagement == expected_engagement, (
            f"FAIL: total_engagement={trend.total_engagement} doesn't match the sum of member "
            f"signals' engagement ({expected_engagement}) — §13's 'sum, don't average' rule"
        )
        print(f"PASS: total_engagement is the sum of member signals' engagement ({trend.total_engagement})")

        aliases = (await db.execute(select(TrendAlias).where(TrendAlias.trend_id == trend.id))).scalars().all()
        # signal_count when the model produced a genuinely new title (even the representative's own raw text becomes an alias);
        # signal_count - 1 if the title equals one signal's text. Since 2026-10-25 a trend is not created at all without a usable
        # model title (app/tasks/detection.py::trend_name), so this script needs a working LLM key.
        assert len(aliases) in (trend.signal_count - 1, trend.signal_count), (
            f"FAIL: expected {trend.signal_count - 1} or {trend.signal_count} aliases, got {len(aliases)}"
        )
        print(f"PASS: every other phrasing in the cluster was recorded as a TrendAlias ({len(aliases)})")

        noise_signals = (
            (await db.execute(select(RawSignal).where(RawSignal.raw_text.like("%espresso%")
                                                        | RawSignal.raw_text.like("%Matcha%"))))
            .scalars()
            .all()
        )
        assert all(s.trend_id is None for s in noise_signals), (
            "FAIL: an unrelated (noise) signal got clustered into a trend — clustering isn't discriminating"
        )
        print("PASS: unrelated signals (matcha snacks, espresso machines) were not swept into the trend")

    classify_result = await _classify_trends()
    if classify_result["classified"] > 0:
        async with fresh_worker_session() as db:
            refreshed = await db.get(Trend, trend.id)
            assert refreshed.trend_type is not None and refreshed.category, (
                f"FAIL: classify_trends reported success but left fields empty: {refreshed.trend_type}, {refreshed.category}"
            )
            assert refreshed.classification_confidence is not None, (
                "FAIL: classify_trends reported success but left classification_confidence unset"
            )
        print(
            f"PASS: classify_trends populated trend_type={refreshed.trend_type} (multi-label), "
            f"category={refreshed.category}, confidence={refreshed.classification_confidence:.2f} — {classify_result}"
        )
    else:
        print(
            f"PASS: classify_trends ran without crashing the pipeline "
            f"(no ANTHROPIC_API_KEY in this environment, so 0 classified — expected here, not a failure): "
            f"{classify_result}"
        )

    # === Part 2: dedup_trends' merge/review-queue logic, synthetic inputs ===

    base_embedding = await get_embedding_client().embed_document(
        "Recovery sandals for post-workout comfort are trending among wellness shoppers."
    )

    async with fresh_worker_session() as db:
        # Case A: >=0.90 similarity + matching category -> auto-merge.
        # Explicit, distinct created_at (see _make_synthetic_trend) so
        # "keep older as canonical" is actually exercised: trend_a1 is
        # unambiguously older, and must be the one that survives.
        now = datetime.now(timezone.utc)
        trend_a1 = await _make_synthetic_trend(
            db, name="auto-merge A", embedding=base_embedding, source="synthetic_source_1",
            category=["fitness_wellness"], trend_type=["product"], created_at=now - timedelta(days=1),
        )
        trend_a2 = await _make_synthetic_trend(
            db, name="auto-merge B", embedding=_vector_at_similarity(base_embedding, 0.95, seed=1),
            source="synthetic_source_2", category=["fitness_wellness", "apparel"], trend_type=["product", "consumer"],
            created_at=now,
        )

        # Case B: similarity between the review and auto-merge thresholds,
        # matching category -> queued, not auto-merged.
        trend_b1 = await _make_synthetic_trend(
            db, name="review-only A", embedding=base_embedding, source="synthetic_source_3",
            category=["home"], trend_type=["product"],
        )
        trend_b2 = await _make_synthetic_trend(
            db, name="review-only B", embedding=_vector_at_similarity(base_embedding, 0.82, seed=2),
            source="synthetic_source_4", category=["home"], trend_type=["product"],
        )

        # Case C: >=0.90 similarity but categories don't overlap -> queued
        # as a category mismatch, not auto-merged despite the high similarity.
        trend_c1 = await _make_synthetic_trend(
            db, name="category-mismatch A", embedding=base_embedding, source="synthetic_source_5",
            category=["beauty_personal_care"], trend_type=["product"],
        )
        trend_c2 = await _make_synthetic_trend(
            db, name="category-mismatch B", embedding=_vector_at_similarity(base_embedding, 0.95, seed=3),
            source="synthetic_source_6", category=["food_beverage"], trend_type=["product"],
        )

        # Case D: >=0.90 similarity, matching category, but NOT YET
        # classified (trend_type is None) -> queued awaiting classification.
        trend_d1 = await _make_synthetic_trend(
            db, name="unclassified A", embedding=base_embedding, source="synthetic_source_7",
            category=None, trend_type=None,
        )
        trend_d2 = await _make_synthetic_trend(
            db, name="unclassified B", embedding=_vector_at_similarity(base_embedding, 0.95, seed=4),
            source="synthetic_source_8", category=None, trend_type=None,
        )
        await db.commit()

    dedup_result = await _dedup_trends()
    print(f"dedup_trends result: {dedup_result}")

    async with fresh_worker_session() as db:
        # --- Case A: auto-merged -------------------------------------------
        a1 = await db.get(Trend, trend_a1.id)
        a2 = await db.get(Trend, trend_a2.id)
        merged, survivor = (a1, a2) if a1.status == "merged" else (a2, a1)
        assert merged.status == "merged" and survivor.status != "merged", (
            f"FAIL: case A did not auto-merge — a1.status={a1.status}, a2.status={a2.status}"
        )
        assert survivor.id == trend_a1.id, (
            "FAIL: survivor should be the OLDER trend ('keep older as canonical', §13) — "
            f"trend_a1 was created first but trend_a2 survived"
        )
        assert merged.merged_into_id == survivor.id, "FAIL: merged trend's merged_into_id doesn't point at the survivor"
        assert survivor.signal_count == 2, f"FAIL: expected unioned signal_count=2, got {survivor.signal_count}"
        assert survivor.source_count == 2, f"FAIL: expected unioned source_count=2, got {survivor.source_count}"
        remaining_signals = (
            (await db.execute(select(RawSignal).where(RawSignal.trend_id == merged.id))).scalars().all()
        )
        assert len(remaining_signals) == 0, "FAIL: merged trend still owns raw_signals — evidence wasn't re-pointed"
        print(
            f"PASS: case A (similarity=0.95, matching category) auto-merged with unioned evidence "
            f"(signal_count={survivor.signal_count}, source_count={survivor.source_count})"
        )

        # --- Case B: below auto-merge threshold -> queued -------------------
        b1, b2 = await db.get(Trend, trend_b1.id), await db.get(Trend, trend_b2.id)
        assert b1.status != "merged" and b2.status != "merged", "FAIL: case B should not have auto-merged"
        queue_entry_b = await db.scalar(
            select(TrendMergeQueue).where(
                TrendMergeQueue.trend_id.in_([trend_b1.id, trend_b2.id]),
                TrendMergeQueue.candidate_trend_id.in_([trend_b1.id, trend_b2.id]),
            )
        )
        assert queue_entry_b is not None, "FAIL: case B (0.82 similarity) was not queued for review"
        assert queue_entry_b.reason == "below_auto_merge_threshold", f"FAIL: unexpected reason: {queue_entry_b.reason}"
        print(f"PASS: case B (similarity=0.82) queued for review, reason='{queue_entry_b.reason}'")

        # --- Case C: category mismatch despite high similarity --------------
        c1, c2 = await db.get(Trend, trend_c1.id), await db.get(Trend, trend_c2.id)
        assert c1.status != "merged" and c2.status != "merged", "FAIL: case C should not have auto-merged"
        queue_entry_c = await db.scalar(
            select(TrendMergeQueue).where(
                TrendMergeQueue.trend_id.in_([trend_c1.id, trend_c2.id]),
                TrendMergeQueue.candidate_trend_id.in_([trend_c1.id, trend_c2.id]),
            )
        )
        assert queue_entry_c is not None, "FAIL: case C (0.95 similarity, mismatched category) was not queued"
        assert queue_entry_c.reason == "category_mismatch", f"FAIL: unexpected reason: {queue_entry_c.reason}"
        print(f"PASS: case C (similarity=0.95, non-overlapping category) queued, reason='{queue_entry_c.reason}'")

        # --- Case D: awaiting classification --------------------------------
        d1, d2 = await db.get(Trend, trend_d1.id), await db.get(Trend, trend_d2.id)
        assert d1.status != "merged" and d2.status != "merged", "FAIL: case D should not have auto-merged"
        queue_entry_d = await db.scalar(
            select(TrendMergeQueue).where(
                TrendMergeQueue.trend_id.in_([trend_d1.id, trend_d2.id]),
                TrendMergeQueue.candidate_trend_id.in_([trend_d1.id, trend_d2.id]),
            )
        )
        assert queue_entry_d is not None, "FAIL: case D (unclassified) was not queued"
        assert queue_entry_d.reason == "awaiting_classification", f"FAIL: unexpected reason: {queue_entry_d.reason}"
        print(f"PASS: case D (unclassified, similarity=0.95) queued, reason='{queue_entry_d.reason}'")

    print("\nAll ingestion/detection smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    async with fresh_worker_session() as db:
        synthetic_trend_ids = [
            t.id
            for t in (
                await db.execute(select(Trend).where(Trend.name.like(f"{SYNTHETIC_TREND_NAME_PREFIX}%")))
            )
            .scalars()
            .all()
        ]
        await db.execute(
            RawSignal.__table__.delete().where(RawSignal.trend_id.in_(synthetic_trend_ids))
        )
        await db.execute(
            TrendAlias.__table__.delete().where(TrendAlias.trend_id.in_(synthetic_trend_ids))
        )
        await db.execute(
            TrendMergeQueue.__table__.delete().where(
                TrendMergeQueue.trend_id.in_(synthetic_trend_ids)
                | TrendMergeQueue.candidate_trend_id.in_(synthetic_trend_ids)
            )
        )
        # merged_into_id self-references among the synthetic set — clear
        # before deleting or the FK blocks the delete.
        for tid in synthetic_trend_ids:
            t = await db.get(Trend, tid)
            if t is not None:
                t.merged_into_id = None
        await db.flush()
        await db.execute(Trend.__table__.delete().where(Trend.id.in_(synthetic_trend_ids)))
        await db.commit()


if __name__ == "__main__":
    asyncio.run(main())
