"""Celery task: the Strength/Relevance half of score_opportunities
(§18/§19) — Opportunity/Confidence (§20/§21) are Sprint 7. Reads the
active scoring_rules version and tags every row with it (BR-018; the exit
criteria's "tagged with the scoring_rules_version used").

Runs per-org, same reasoning as app/tasks/mapping.py: ClientRelevance is
inherently per-org, and this is exactly the shape §12's job table
describes ("Per-org isolation; failed org logged, others proceed"). Only
scores (trend, org) pairs where the org has >=1 trend_product_mapping row
for that trend — product_semantic_fit has nothing to read otherwise, and
BR-006 gates the eventual Opportunity the same way.

Every input that needs an LLM call (audience inference, geography/price
classification, purchase-intent classification, novelty) is lazily
computed once and cached on the row (Trend.audience_embedding/geography/
price_band, RawSignal.has_purchase_intent) — never recomputed on a later
run. This is what makes the exit criteria's "fixed inputs reproduce
identical scores" hold: once every input is cached, re-running this job
against unchanged data is pure deterministic arithmetic, no LLM calls at
all on the second run.

Several formula inputs need a normalization or a decay curve the source
document names but doesn't give a formula for — each one is called out at
its own computation, not left as a silent guess.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

import numpy as np
from sqlalchemy import exists, func, select

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.llm import (
    GEOGRAPHY_TAXONOMY,
    PRICE_BAND_TAXONOMY,
    INTENT_SAMPLE_SIZE,  # noqa: F401 — read by tests
    PURCHASE_INTENT_TAXONOMY,
    get_embedding_client,
    get_llm_client,
    newest_sample,
)
from app.org_status import active_organization_ids
from app.models import (
    BusinessProfile,
    Organization,
    Product,
    RawSignal,
    ScoringRule,
    Trend,
    TrendMetric,
    TrendProductMapping,
    TrendRelevanceScore,
)
from app.scoring_calibration import calibration_value
from app.worker import celery_app


def _cosine(a, b) -> float:
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 0 else 0.0


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


@celery_app.task(name="app.tasks.relevance.score_trend_relevance_task")
def score_trend_relevance_task() -> dict:
    return asyncio.run(_score_all_orgs())


@track_job("score_trend_relevance")
async def _score_all_orgs() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(active_organization_ids())).scalars().all()]
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        if active_rule is None:
            raise RuntimeError("No active scoring_rules version — BR-018 requires one at all times")

    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _score_org(org_id, active_rule.version, active_rule.params_json, skip_unchanged=True)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, per §12's job table
            results[org_id] = {"error": str(exc)}
            failed += 1
    return {"organizations": len(org_ids), "failed": failed, "results": results}


async def _score_org(organization_id: str, rules_version: str, params: dict, skip_unchanged: bool = False) -> dict:
    """skip_unchanged (the scheduled run): trends already scored today that have not changed since are left as they are. The
    analysis after an upload (app/pipeline.py) scores everything, since a changed profile is not seen here."""
    strength_weights = params["trend_strength"]
    relevance_weights = params["client_relevance"]
    calibration = params.get("calibration")

    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)

        org_uuid = uuid.UUID(organization_id)
        profile = await db.get(BusinessProfile, org_uuid)
        active_products = (await db.execute(select(Product).where(Product.status == "active"))).scalars().all()
        org_categories = {p.category for p in active_products if p.category}

        trend_ids_with_mappings = (
            (
                await db.execute(
                    select(TrendProductMapping.trend_id)
                    .where(TrendProductMapping.organization_id == org_uuid)
                    .distinct()
                )
            )
            .scalars()
            .all()
        )

        unchanged = await _unchanged_since_scored_today(db, org_uuid, rules_version) if skip_unchanged else set()
        scored, skipped = 0, 0
        for trend_id in trend_ids_with_mappings:
            if trend_id in unchanged:
                skipped += 1
                continue
            trend = await db.get(Trend, trend_id)
            if trend is None or trend.status == "merged":
                continue

            trend_strength = await _compute_trend_strength(db, trend, strength_weights, calibration)
            client_relevance = await _compute_client_relevance(
                db, trend, org_uuid, profile, org_categories, relevance_weights
            )

            db.add(
                TrendRelevanceScore(
                    trend_id=trend.id,
                    organization_id=org_uuid,
                    trend_strength=trend_strength,
                    client_relevance=client_relevance,
                    lifecycle_stage=trend.lifecycle_stage,
                    scoring_rules_version=rules_version,
                )
            )
            scored += 1

        await db.commit()
        return {"scored": scored, "unchanged": skipped, "scoring_rules_version": rules_version}


async def _unchanged_since_scored_today(db, org_uuid: uuid.UUID, rules_version: str) -> set:
    """Trends scored for this organization today (UTC) with these rules, with no signal and no product match newer than that score.
    They are scored again the next day (persistence and recency move by the day) or as soon as a signal or a match arrives."""
    last = (
        select(TrendRelevanceScore.trend_id, func.max(TrendRelevanceScore.computed_at).label("at"))
        .where(TrendRelevanceScore.organization_id == org_uuid, TrendRelevanceScore.scoring_rules_version == rules_version)
        .group_by(TrendRelevanceScore.trend_id)
        .subquery()
    )
    newer_signal = exists().where(RawSignal.trend_id == last.c.trend_id, RawSignal.ingested_at > last.c.at)
    newer_match = exists().where(
        TrendProductMapping.trend_id == last.c.trend_id,
        TrendProductMapping.organization_id == org_uuid,
        TrendProductMapping.created_at > last.c.at,
    )
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return set((await db.execute(select(last.c.trend_id).where(last.c.at >= today, ~newer_signal, ~newer_match))).scalars().all())


# --- TrendStrength (§18) -----------------------------------------------------


async def _compute_trend_strength(db, trend: Trend, weights: dict, calibration: dict | None = None) -> float:
    velocity = await _velocity_input(db, trend, calibration)
    persistence = _persistence_input(trend, calibration)
    source_confirmation = min(trend.source_count / calibration_value(calibration, "max_expected_sources"), 1.0)
    commercial_intent = await _commercial_intent_input(db, trend)
    novelty = await _novelty_input(trend)
    volatility_penalty = await _volatility_penalty_input(db, trend)

    raw = (
        weights["velocity"] * velocity
        + weights["persistence"] * persistence
        + weights["source_confirmation"] * source_confirmation
        + weights["commercial_intent"] * commercial_intent
        + weights["novelty"] * novelty
        + weights["volatility_penalty"] * volatility_penalty
    )
    return 100 * _clamp01(raw)


async def _velocity_input(db, trend: Trend, calibration: dict | None = None) -> float:
    today = date.today()
    latest = await db.scalar(
        select(TrendMetric)
        .where(TrendMetric.trend_id == trend.id, TrendMetric.period_date <= today)
        .order_by(TrendMetric.period_date.desc())
        .limit(1)
    )
    if latest is None or latest.velocity is None:
        return 0.0
    # [ASSUMPTION] see settings.trend_strength_velocity_reference's comment.
    return _clamp01(latest.velocity / calibration_value(calibration, "velocity_reference"))


def _persistence_input(trend: Trend, calibration: dict | None = None) -> float:
    days = (date.today() - trend.created_at.date()).days
    return _clamp01(days / calibration_value(calibration, "persistence_days"))


# Several model calls at a time; which signals are asked about: app/llm.py::newest_sample.
INTENT_CONCURRENCY = 6


async def _commercial_intent_input(db, trend: Trend) -> float:
    signals = (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend.id))).scalars().all()
    if not signals:
        return 0.5  # unknown, not "no intent": neutral, like novelty/audience/price
    sample = newest_sample(signals)
    gate = asyncio.Semaphore(INTENT_CONCURRENCY)

    async def classify(signal: RawSignal) -> None:
        async with gate:
            try:
                result = await get_llm_client().classify(
                    signal.raw_text, PURCHASE_INTENT_TAXONOMY, multi_label=False, max_labels=1
                )
                signal.has_purchase_intent = "purchase_intent" in result.labels
            except Exception:  # noqa: BLE001 — leave unknown, excluded from the ratio below
                pass

    await asyncio.gather(*(classify(s) for s in sample if s.has_purchase_intent is None))
    known = [s.has_purchase_intent for s in sample if s.has_purchase_intent is not None]
    # Neutral 0.5 when the AI classification failed for every signal (was 0.0,
    # which silently scored an unknown as "no buying intent").
    return (sum(known) / len(known)) if known else 0.5


async def _novelty_input(trend: Trend) -> float:
    # Migration 0029 — this used to call the LLM fresh on every single
    # run with nothing to cache into, contradicting this module's own
    # "lazily computed once and cached... fixed inputs reproduce
    # identical scores" docstring promise. Never observable before a
    # working LLM key existed (every call silently fell back to the same
    # neutral 0.5 every time); a real provider (Groq/Anthropic) legitimately
    # samples a slightly different novelty score call-to-call, so without
    # caching, trend_strength drifted on every re-run of unchanged data.
    if trend.novelty_score is None:
        try:
            trend.novelty_score = _clamp01(await get_llm_client().score_novelty(trend.name))
        except Exception:  # noqa: BLE001 — neutral rather than crashing the whole score
            return 0.5
    return trend.novelty_score


async def _volatility_penalty_input(db, trend: Trend) -> float:
    """Coefficient of variation (std/mean) of weekly signal volume over
    the trailing N weeks — see settings.trend_strength_volatility_window_weeks's
    comment on why this specific normalization, not one the spec gives.
    """
    window_start = date.today() - timedelta(weeks=settings.trend_strength_volatility_window_weeks)
    metrics = (
        (
            await db.execute(
                select(TrendMetric).where(TrendMetric.trend_id == trend.id, TrendMetric.period_date >= window_start)
            )
        )
        .scalars()
        .all()
    )
    if len(metrics) < 2:
        return 0.0
    weekly: dict[int, int] = {}
    for m in metrics:
        week = (date.today() - m.period_date).days // 7
        weekly[week] = weekly.get(week, 0) + m.signal_volume
    volumes = list(weekly.values())
    mean = sum(volumes) / len(volumes)
    if mean == 0:
        return 0.0
    std = (sum((v - mean) ** 2 for v in volumes) / len(volumes)) ** 0.5
    return _clamp01(std / mean)


# --- ClientRelevance (§19) ---------------------------------------------------


async def _compute_client_relevance(
    db, trend: Trend, org_id: uuid.UUID, profile: BusinessProfile | None, org_categories: set, weights: dict
) -> float:
    product_semantic_fit = await _product_semantic_fit_input(db, trend, org_id)
    audience_overlap = await _audience_overlap_input(db, trend, profile)
    category_coverage = await _category_coverage_input(db, trend, org_id, org_categories)
    geography_fit = await _geography_fit_input(db, trend, profile)
    price_position_fit = await _price_position_fit_input(db, trend, profile)
    brand_constraint_penalty = _brand_constraint_penalty_input(db, trend, profile)

    raw = (
        weights["product_semantic_fit"] * product_semantic_fit
        + weights["audience_overlap"] * audience_overlap
        + weights["category_coverage"] * category_coverage
        + weights["geography_fit"] * geography_fit
        + weights["price_position_fit"] * price_position_fit
        + weights["brand_constraint_penalty"] * brand_constraint_penalty
    )
    return 100 * _clamp01(raw)


async def _product_semantic_fit_input(db, trend: Trend, org_id: uuid.UUID) -> float:
    best = await db.scalar(
        select(TrendProductMapping.match_score)
        .where(TrendProductMapping.trend_id == trend.id, TrendProductMapping.organization_id == org_id)
        .order_by(TrendProductMapping.match_score.desc())
        .limit(1)
    )
    return float(best) if best is not None else 0.0


async def _audience_overlap_input(db, trend: Trend, profile: BusinessProfile | None) -> float:
    # §19's exact rule for a missing client profile: neutral 0.5. Extended
    # the same way if the trend side is missing (inference failed) —
    # documented extension, not stated for this exact case in the source.
    if profile is None or profile.audience_embedding is None:
        return 0.5

    if trend.audience_embedding is None:
        try:
            description = await get_llm_client().infer_audience_description(trend.name)
            trend.audience_embedding = await get_embedding_client().embed_document(description)
        except Exception:  # noqa: BLE001
            return 0.5

    if trend.audience_embedding is None:
        return 0.5
    return _clamp01(_cosine(trend.audience_embedding, profile.audience_embedding))


async def _category_coverage_input(db, trend: Trend, org_id: uuid.UUID, org_categories: set) -> float:
    if not org_categories:
        return 0.0
    mapped_categories = (
        (
            await db.execute(
                select(Product.category)
                .join(TrendProductMapping, TrendProductMapping.product_id == Product.id)
                .where(TrendProductMapping.trend_id == trend.id, TrendProductMapping.organization_id == org_id)
                .distinct()
            )
        )
        .scalars()
        .all()
    )
    touched = {c for c in mapped_categories if c} & org_categories  # market ideas don't widen coverage
    return len(touched) / len(org_categories)


async def _geography_fit_input(db, trend: Trend, profile: BusinessProfile | None) -> float:
    # Every trend on this server is built from its own market's data, and the taxonomy holds that one market: asking the model
    # could only answer it or nothing (and an empty answer was asked again on every run). Set without a model call.
    if trend.geography is None:
        trend.geography = list(GEOGRAPHY_TAXONOMY)

    trend_geo = set(trend.geography)
    client_geo = set((profile.geography if profile else None) or [settings.market])
    # Onboarding's "Global Multi-Region" market: a seller everywhere is in
    # every trend's market.
    if "GLOBAL" in client_geo or trend_geo >= client_geo:
        return 1.0
    # [ASSUMPTION] "else decayed" isn't given a formula — partial credit by
    # intersection share of the client's own markets, not an arbitrary flat value.
    return _clamp01(len(trend_geo & client_geo) / len(client_geo)) if client_geo else 0.0


async def _price_position_fit_input(db, trend: Trend, profile: BusinessProfile | None) -> float:
    if trend.price_band is None:
        try:
            result = await get_llm_client().classify(
                trend.name, PRICE_BAND_TAXONOMY, multi_label=False, max_labels=1
            )
            trend.price_band = result.labels[0] if result.labels else None
        except Exception:  # noqa: BLE001
            pass

    client_price = profile.price_position if profile else None
    if trend.price_band is None or client_price is None:
        return 0.5  # neutral — same convention as audience_overlap's missing-data case
    return 1.0 if trend.price_band == client_price else 0.5


def _brand_constraint_penalty_input(db, trend: Trend, profile: BusinessProfile | None) -> float:
    if profile is None or not profile.brand_constraints:
        return 0.0
    haystack = trend.name.lower()
    return 1.0 if any(keyword.lower() in haystack for keyword in profile.brand_constraints) else 0.0
