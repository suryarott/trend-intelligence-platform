"""Celery task: the Opportunity/Confidence half of score_opportunities
(§20/§21), plus generate_recommendations (§22) — the decision + the
mandatory explanation object. Reads the active scoring_rules version
(v2, migration 0011 — v1 only ever had Sprint 5-6's weights) and writes
Opportunity/Confidence onto the SAME trend_relevance_scores row Sprint
5-6's score_trend_relevance created (see that column's comment in
app/models.py — this is completing one scoring cycle, not starting a
new one).

Runs per-org, same reasoning as app/tasks/mapping.py and
app/tasks/relevance.py: everything here is inherently per-org.

BR-006: an Opportunity row is created only for (trend, org) pairs with
>=1 active trend_product_mapping — genuinely absent otherwise, not
stored-and-hidden ("no mapping -> no opportunity, effectively IGNORE
without cluttering the pipeline"). A pair WITH a mapping still gets a
row regardless of the resulting action (including IGNORE/MONITOR) --
those are real recommendations, just de-emphasized in the UI (BR-017),
never silently dropped.

_decide_action() applies §22's decision table exactly as pseudocode, in
order -- see the Pilates example in §24: a naive "PEAK always -> MARKET"
reading is wrong once Opportunity drops below 55 (falls through to the
generic ">=30 -> MONITOR" rule instead). Verified against that exact
worked example in scripts/opportunity_smoke_test.py, not just against
this file's own logic.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.intent_rules import brand_launch
from app.llm import ExplanationText, get_llm_client, llm_job, newest_sample
from app.market_trend import opportunity_factor, readings_for, search_keyword
from app.marketplace_momentum import RANK_METRICS, product_momentum
from app.opportunity_cleanup import expire_orphaned_opportunities
from app.org_status import active_organization_ids
from app.models import (
    BusinessProfile,
    Opportunity,
    OpportunityFeedback,
    Organization,
    Product,
    RawSignal,
    Recommendation,
    ScoringRule,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
)
from app.scoring_calibration import calibration_value
from app.worker import celery_app


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


@celery_app.task(name="app.tasks.opportunity.score_opportunities_task")
def score_opportunities_task() -> dict:
    return asyncio.run(_score_all_orgs())


@track_job("score_opportunities")
async def _score_all_orgs() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(active_organization_ids())).scalars().all()]
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        if active_rule is None:
            raise RuntimeError("No active scoring_rules version — BR-018 requires one at all times")

    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _score_org(org_id, active_rule.version, active_rule.params_json)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, per §12's job table
            results[org_id] = {"error": str(exc)}
            failed += 1
    return {"organizations": len(org_ids), "failed": failed, "results": results}


async def _score_org(organization_id: str, rules_version: str, params: dict) -> dict:
    opportunity_params = params["opportunity"]
    confidence_weights = params["confidence"]
    calibration = params.get("calibration")
    thresholds = params["recommendation_thresholds"]

    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        org_uuid = uuid.UUID(organization_id)
        profile = await db.get(BusinessProfile, org_uuid)

        latest_scores = await _latest_relevance_scores(db, org_uuid)

        scored, opportunities_written, recommendations_written = 0, 0, 0
        for score_row in latest_scores:
            trend = await db.get(Trend, score_row.trend_id)
            if trend is None or trend.status == "merged":
                continue

            # BR-006 gate.
            mapping_count = await db.scalar(
                select(func.count())
                .select_from(TrendProductMapping)
                .where(TrendProductMapping.trend_id == trend.id, TrendProductMapping.organization_id == org_uuid)
            )
            if not mapping_count:
                continue

            confidence = await _compute_confidence(db, trend, profile, org_uuid, confidence_weights, calibration)
            opportunity = await _compute_opportunity(db, trend, score_row, opportunity_params)
            action = _decide_action(
                opportunity, confidence, trend.lifecycle_stage, score_row.client_relevance, thresholds
            )

            score_row.opportunity = opportunity
            score_row.confidence = confidence
            scored += 1

            opp = await _upsert_opportunity(db, score_row, org_uuid, trend.id, action)
            opportunities_written += 1

            await _write_recommendation(db, opp, trend, org_uuid, confidence, action)
            recommendations_written += 1

        # Opportunities whose trend no longer matches anything the client sells or watches.
        expired = await expire_orphaned_opportunities(db, org_uuid)
        await db.commit()
        return {
            "scored": scored,
            "opportunities": opportunities_written,
            "recommendations": recommendations_written,
            "expired": expired,
            "scoring_rules_version": rules_version,
        }


async def _latest_relevance_scores(db, org_uuid: uuid.UUID) -> list[TrendRelevanceScore]:
    """Most recent row per trend for this org — trend_relevance_scores is
    append-only (see its model docstring), so "the current score" means
    the latest computed_at per trend_id, not every historical row.
    """
    rows = (
        (
            await db.execute(
                select(TrendRelevanceScore)
                .where(TrendRelevanceScore.organization_id == org_uuid)
                .order_by(TrendRelevanceScore.computed_at.desc())
            )
        )
        .scalars()
        .all()
    )
    seen: set[uuid.UUID] = set()
    latest = []
    for row in rows:
        if row.trend_id not in seen:
            seen.add(row.trend_id)
            latest.append(row)
    return latest


# --- Confidence (§21) ---------------------------------------------------------


async def _compute_confidence(
    db, trend: Trend, profile: BusinessProfile | None, org_uuid: uuid.UUID, weights: dict, calibration: dict | None = None
) -> float:
    source_confirmation = min(trend.source_count / calibration_value(calibration, "max_expected_sources"), 1.0)
    signal_recency = await _signal_recency_input(db, trend, calibration)
    # §14's output, reused directly — no separate computation needed.
    classification_confidence = trend.classification_confidence if trend.classification_confidence is not None else 0.5
    profile_completeness = _profile_completeness_input(profile)
    historical_accuracy = await _historical_accuracy_input(db, org_uuid)

    raw = (
        weights["source_confirmation"] * source_confirmation
        + weights["signal_recency"] * signal_recency
        + weights["classification_confidence"] * classification_confidence
        + weights["profile_completeness"] * profile_completeness
        + weights["historical_accuracy"] * historical_accuracy
    )
    return 100 * _clamp01(raw)


# §21's fifth Confidence input needs at least this many feedback rows
# before trusting the ratio over the neutral cold-start default — same
# "insufficient data, stay neutral rather than let one lucky/unlucky
# data point swing a whole formula input" instinct as
# apps/forecasting-engine's own MINIMUM_WEEKS_FOR_OUTCOME_TRACKING gate
# (app/jobs/forecast_outcomes.py) for the sibling forecasting-accuracy
# feedback loop. [ASSUMPTION] — not a number the spec itself states,
# same status as every other undetermined constant already flagged this
# way in this file (e.g. _signal_recency_input's 14-day decay shape).
_MIN_FEEDBACK_FOR_HISTORICAL_ACCURACY = 3


async def _historical_accuracy_input(db, org_uuid: uuid.UUID) -> float:
    """§21's fifth Confidence input — no longer permanently stuck at the
    spec's own 0.5 cold-start default (see this function's git history:
    OpportunityFeedback, migration 0031, is the "outcomes table" that
    didn't exist before, closing §34's own named "Submit feedback/
    outcomes" gap).

    The ratio of 'accurate' feedback over all feedback this org has ever
    submitted, across every opportunity — global per-org, not per-trend:
    any single trend rarely accumulates enough feedback rows on its own
    for a stable ratio, and §21 asks for a general "how reliable have our
    calls been for this client" input, not a per-trend one.

    Stays at the spec's own 0.5 cold-start default until an org has
    submitted at least _MIN_FEEDBACK_FOR_HISTORICAL_ACCURACY rows — an
    org with zero or one feedback submissions gets exactly the same
    behavior as before this feature existed, not a noisy number from a
    single data point.
    """
    counts = (
        await db.execute(
            select(OpportunityFeedback.rating, func.count())
            .where(OpportunityFeedback.organization_id == org_uuid)
            .group_by(OpportunityFeedback.rating)
        )
    ).all()
    total = sum(count for _, count in counts)
    if total < _MIN_FEEDBACK_FOR_HISTORICAL_ACCURACY:
        return 0.5
    accurate = next((count for rating, count in counts if rating == "accurate"), 0)
    return accurate / total


async def _signal_recency_input(db, trend: Trend, calibration: dict | None = None) -> float:
    """§21: "how fresh is the most recent signal, decays over 14 days" —
    linear decay to 0 at 14 days, [ASSUMPTION] since the spec names the
    input but not this specific decay shape.
    """
    latest_signal_at = await db.scalar(select(func.max(RawSignal.ingested_at)).where(RawSignal.trend_id == trend.id))
    if latest_signal_at is None:
        return 0.0
    days_since = (datetime.now(timezone.utc) - latest_signal_at).days
    return _clamp01(1 - days_since / calibration_value(calibration, "signal_recency_days"))


def _profile_completeness_input(profile: BusinessProfile | None) -> float:
    """[ASSUMPTION] "fill rate" read as the fraction of BusinessProfile's
    five optional-at-signup fields that are populated — the spec names
    the input but not which fields count.
    """
    if profile is None:
        return 0.0
    fields = [
        profile.audience_description,
        profile.geography,
        profile.price_position,
        profile.brand_constraints,
        profile.competitors,
    ]
    return sum(1 for f in fields if f) / len(fields)


# --- Opportunity (§20) ---------------------------------------------------------


async def _compute_opportunity(db, trend: Trend, score_row: TrendRelevanceScore, params: dict) -> float:
    base = score_row.trend_strength * 0.5 + score_row.client_relevance * 0.5
    # Unknown lifecycle_stage (compute_lifecycle hasn't run yet for this
    # trend) -> neutral 1.0 multiplier. Not a spec case; documented rather
    # than silently defaulting to some named stage's value.
    timing_multiplier = params["timing_multiplier"].get(trend.lifecycle_stage, 1.0)
    # "from optional sales/margin data, else neutral" — no sales/margin
    # ingestion exists (§11: Phase 2), so this is always the "else neutral"
    # branch, which is the spec's own stated default, not a proxy for it.
    commercial_potential = 0.0
    saturation_penalty = await _saturation_penalty_input(db, trend)
    # Rule versions without market_trend_weight (v3) leave this at 0: unchanged scoring.
    market_trend_weight = params.get("market_trend_weight", 0.0)
    market_trend = (
        await _market_trend_input(db, trend.id, score_row.organization_id) if market_trend_weight else 0.0
    )
    # Rule versions without marketplace_momentum_weight leave this at 0: unchanged scoring.
    momentum_weight = params.get("marketplace_momentum_weight", 0.0)
    momentum = (
        await _marketplace_momentum_input(db, trend.id, score_row.organization_id) if momentum_weight else 0.0
    )

    raw = (
        base
        * timing_multiplier
        * (1 + params["commercial_potential_weight"] * commercial_potential)
        * (1 + market_trend_weight * market_trend)
        * (1 + momentum_weight * momentum)
        * (1 - params["saturation_penalty_weight"] * saturation_penalty)
    )
    return max(0.0, min(100.0, raw))


async def _mapped_products(db, trend_id: uuid.UUID, org_id: uuid.UUID) -> list[Product]:
    """The client's products mapped to this trend, best match first, their own products before market ideas."""
    return list(
        (
            await db.execute(
                select(Product)
                .join(TrendProductMapping, TrendProductMapping.product_id == Product.id)
                .where(TrendProductMapping.trend_id == trend_id, TrendProductMapping.organization_id == org_id)
                .order_by((Product.status != "active"), TrendProductMapping.match_score.desc())
            )
        ).scalars().all()
    )


async def _market_trend_input(db, trend_id: uuid.UUID, org_id: uuid.UUID) -> float:
    """-1..+1 from the Google Trends reading of the client's best-matching
    product for this trend (their own products before market ideas). 0 when no
    mapped product has a fresh reading: no data is not a falling market."""
    mapped = await _mapped_products(db, trend_id, org_id)
    keywords = [k for k in (search_keyword(p) for p in mapped) if k]
    readings = await readings_for(db, keywords)
    for keyword in keywords:
        if keyword in readings:
            return opportunity_factor(readings[keyword].score)
    return 0.0


async def _marketplace_momentum_input(db, trend_id: uuid.UUID, org_id: uuid.UUID) -> float:
    """-1..+1 from the marketplace momentum (app/marketplace_momentum.py) of the client's best-matching product for this
    trend that has Amazon rank movements. 0 when none has: no data is not a falling product."""
    for product in await _mapped_products(db, trend_id, org_id):
        momentum = await product_momentum(db, product)
        if any(mv.metric in RANK_METRICS for mv in momentum.movements):
            return momentum.factor
    return 0.0


async def _saturation_penalty_input(db, trend: Trend) -> float:
    """§20: "[ASSUMPTION] proxy: source density of 'brand launch'
    language in signals" — built as real infrastructure (a per-signal
    LLM classification, cached), same pattern as Sprint 5-6's
    commercial_intent/has_purchase_intent.
    """
    signals = (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend.id))).scalars().all()
    if not signals:
        return 0.0
    # Read over the newest signals only, like the purchase-intent check: uncapped, one India trend's backlog of thousands of
    # scraped signals spent the whole day's model budget here (2026-11-17).
    sample = newest_sample(signals)
    for signal in sample:  # by rules, no model call (app/intent_rules.py); kept on the signal as before
        signal.mentions_brand_launch = brand_launch(signal.raw_text)
    return sum(s.mentions_brand_launch for s in sample) / len(sample)


# --- Decision (§22, BR-004/006/007) ---------------------------------------------


def _decide_action(
    opportunity: float, confidence: float, lifecycle_stage: str | None, client_relevance: float, thresholds: dict
) -> str:
    """§22's pseudocode, translated line for line — order matters (each
    check is a fallthrough, not independent). BR-004: confidence below
    the gate caps action at MONITOR regardless of how high Opportunity is.
    """
    if confidence < thresholds["confidence_gate"]:
        return "MONITOR"
    if opportunity >= thresholds["opportunity_act_now"] and lifecycle_stage in ("EMERGING", "ACCELERATING"):
        return "ACT_NOW"
    if opportunity >= thresholds["opportunity_act_now"] and lifecycle_stage == "PEAK":
        return "MARKET"
    if opportunity >= thresholds["opportunity_test_or_market"] and lifecycle_stage in ("EMERGING", "ACCELERATING"):
        return "TEST"
    if opportunity >= thresholds["opportunity_test_or_market"] and lifecycle_stage == "PEAK":
        return "MARKET"
    if opportunity >= thresholds["opportunity_monitor_floor"]:
        return "MONITOR"
    if lifecycle_stage in ("DECLINING", "DORMANT") and client_relevance >= thresholds["declining_relevance_recurrence_watch"]:
        return "MONITOR"  # possible recurrence
    return "IGNORE"


async def _upsert_opportunity(
    db, score_row: TrendRelevanceScore, org_uuid: uuid.UUID, trend_id: uuid.UUID, action: str
) -> Opportunity:
    existing = await db.scalar(
        select(Opportunity).where(Opportunity.trend_id == trend_id, Opportunity.organization_id == org_uuid)
    )
    if existing is not None:
        existing.action = action
        if existing.status == "expired":  # the match is back (industry re-added, product re-created)
            existing.status = "active"
        existing.trend_relevance_score_id = score_row.id
        await db.flush()
        return existing
    opportunity_row = Opportunity(
        trend_relevance_score_id=score_row.id, organization_id=org_uuid, trend_id=trend_id, action=action
    )
    db.add(opportunity_row)
    await db.flush()
    return opportunity_row


# --- Recommendation / explanation (§22, §25.4) ----------------------------------


async def _write_recommendation(
    db, opportunity_row: Opportunity, trend: Trend, org_uuid: uuid.UUID, confidence: float, action: str
) -> None:
    mapping_rows = (
        await db.execute(
            select(TrendProductMapping, Product.name, Product.status)
            .join(Product, Product.id == TrendProductMapping.product_id)
            .where(TrendProductMapping.trend_id == trend.id, TrendProductMapping.organization_id == org_uuid)
            # The client's own products first (the purchase recommendation reads
            # the primary one), market ideas they don't sell yet after.
            .order_by((Product.status != "active"), TrendProductMapping.match_score.desc())
        )
    ).all()
    affected_products = [
        {
            "product_id": str(mapping.product_id),
            "product_name": name,
            "role": "primary" if i == 0 else "secondary",
            "match_score": mapping.match_score,
            "in_catalogue": status == "active",
        }
        for i, (mapping, name, status) in enumerate(mapping_rows)
    ]

    sample_signals = (
        (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend.id).limit(5))).scalars().all()
    )

    # Exactly what the model is given — nothing else, so it can't assert a
    # fact this evidence doesn't support (§25.4).
    evidence = {
        "trend_name": trend.name,
        "category": trend.category,
        "lifecycle_stage": trend.lifecycle_stage,
        "action": action,
        "affected_products": [
            p["product_name"] if p["in_catalogue"] else f"{p['product_name']} (a market idea: not in the client's catalogue yet)"
            for p in affected_products
        ],
        "sample_signals": [s.raw_text for s in sample_signals],
    }

    # The same facts (sample signals aside) as the stored explanation: keep its text. Before 2026-11-19 every explanation was written
    # again every 2 hours, unchanged: about 1,500 model calls a day for the US clients' 126 opportunities.
    evidence_key = hashlib.sha256(
        json.dumps({k: v for k, v in evidence.items() if k != "sample_signals"}, sort_keys=True, default=str).encode()
    ).hexdigest()[:16]
    existing = await db.scalar(select(Recommendation).where(Recommendation.opportunity_id == opportunity_row.id))
    if existing is not None and (existing.explanation_json or {}).get("evidence_key") == evidence_key:
        existing.explanation_json = {**existing.explanation_json, "affected_products": affected_products, "confidence": confidence}
        return

    written = True
    try:
        with llm_job("explanations"):  # client-facing: its own share, and it may use the client reserve (app/llm.py)
            explanation_text = await get_llm_client().generate_explanation(evidence)
    except Exception:  # noqa: BLE001 — a recommendation with a generic explanation beats no recommendation at all
        explanation_text = ExplanationText(
            why_matched=f"Matched via {trend.source_count} source(s) reporting this trend.",
            risks=["Explanation generation unavailable this cycle — review the evidence manually before acting."],
            suggested_next_step="Review the underlying signals before proceeding.",
        )
        written = False  # no evidence_key: written again next run

    explanation_json = {
        "why_matched": explanation_text.why_matched,
        "evidence_links": [str(s.id) for s in sample_signals],
        "affected_products": affected_products,
        "lifecycle": trend.lifecycle_stage,
        "confidence": confidence,
        "risks": explanation_text.risks,
        "suggested_next_step": explanation_text.suggested_next_step,
    }
    if written:
        explanation_json["evidence_key"] = evidence_key

    if existing is not None:
        existing.explanation_json = explanation_json
        existing.evidence_refs = [s.id for s in sample_signals]
        existing.risks = explanation_text.risks
    else:
        db.add(
            Recommendation(
                opportunity_id=opportunity_row.id,
                organization_id=org_uuid,
                explanation_json=explanation_json,
                evidence_refs=[s.id for s in sample_signals],
                risks=explanation_text.risks,
            )
        )
