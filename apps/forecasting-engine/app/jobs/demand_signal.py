"""Phase-1 DemandSignal (docs/FORECASTING_ENGINE_PLAN.md §3.2) — a
transparent, versioned formula, not a trained model (there's no
sales-history label to train against yet — see the plan doc's own
reasoning). Blends the platform's existing Opportunity score with
DataForSEO search-volume growth, category popularity, and a lifecycle
multiplier, into one product_demand_signals row per (product, trend) that
has cleared BR-005's mapping threshold — same natural key as
PurchaseRecommendation.

Implements the §2 cold-start fallback chain explicitly:
  1. product   — an active trend mapping exists; use its own inputs.
  2. category  — no mapping, but the product's category has a
                 category_demand_signals row; fall back to that.
  3. neutral_prior — neither exists; a flat, clearly-flagged low-confidence
                 default (BR-014's "flag, don't silently score at 0"
                 instinct, applied here).

Runs per-org, same reasoning as apps/api's purchase_recommendation.py:
everything read here (products, trend_product_mapping,
trend_relevance_scores) is that org's tenant data, RLS-protected, and
app_forecasting has no BYPASSRLS (migration 0024) — every read AND write
below runs inside a `set_tenant()`-scoped transaction per org.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.category_keywords import keywords_for_category
from app.db import (
    active_organizations,
    category_demand_signals,
    demand_signal_snapshots,
    forecast_rules,
    organizations,
    product_demand_signals,
    products,
    session,
    set_tenant,
    trend_product_mapping,
    trend_relevance_scores,
    trends,
)
from app.jobs import track_job
from app.keyword_cache import get_search_volume
from app.product_keywords import keyword_for_product

NEUTRAL_PRIOR = 50.0  # BR-011/historical_accuracy's own cold-start convention: neutral, not 0.
NEUTRAL_PRIOR_CONFIDENCE = 20.0  # below any reasonable confidence_gate — always renders "low confidence"


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


async def _active_forecast_rules() -> tuple[str, dict]:
    async with session() as db:
        row = (
            await db.execute(select(forecast_rules.c.version, forecast_rules.c.params_json).where(forecast_rules.c.active.is_(True)))
        ).first()
    if row is None:
        raise RuntimeError("No active forecast_rules version — BR-018's pattern requires one at all times")
    return row.version, row.params_json


async def _latest_category_signal(category: str | None) -> dict | None:
    if category is None:
        return None
    async with session() as db:
        row = (
            await db.execute(
                select(category_demand_signals.c.popularity_score, category_demand_signals.c.search_volume_contribution)
                .where(category_demand_signals.c.category == category)
                .order_by(category_demand_signals.c.computed_at.desc())
                .limit(1)
            )
        ).first()
    if row is None or row.popularity_score is None:
        return None
    return {"popularity_score": float(row.popularity_score), "search_volume_contribution": row.search_volume_contribution}


async def _all_org_ids() -> list[str]:
    """Every org, not just ones with products — same reasoning as
    apps/api's purchase_recommendation.py::_compute_all_orgs querying
    Organization.id directly rather than deriving it from a tenant table.
    `organizations` carries no RLS (see app/db.py's own comment), so this
    is the one query in this job that doesn't need set_tenant() first —
    it's how every other org-scoped query below learns which org to scope
    to in the first place."""
    async with session() as db:
        rows = (await db.execute(active_organizations())).scalars().all()
    return [str(r) for r in rows]


def _demand_signal_formula(
    opportunity: float | None, search_volume_growth_pct: float | None, category_popularity: float | None,
    lifecycle_stage: str | None, params: dict,
) -> tuple[float, dict]:
    """§3.2's formula. Each *_contribution is independently 0-100 so the UI
    can show the breakdown (BR-017); missing inputs fall back to a neutral
    50 for that ONE component rather than failing the whole computation —
    the same "low_profile_completeness lowers Confidence, not Relevance
    itself" instinct §19's own edge case describes, applied here to
    DemandSignal's own inputs.
    """
    opportunity_contribution = opportunity if opportunity is not None else NEUTRAL_PRIOR
    search_volume_contribution = _clamp(50 + (search_volume_growth_pct or 0) * 1.0) if search_volume_growth_pct is not None else NEUTRAL_PRIOR
    category_contribution = category_popularity if category_popularity is not None else NEUTRAL_PRIOR

    lifecycle_multiplier = params["lifecycle_multiplier"].get(lifecycle_stage, 1.0)
    # Same [0.4, 1.15] multiplier range as purchase_recommendation.py's
    # lifecycle_adjustment (migration 0023) — mapped linearly onto 0-100
    # so it can sit alongside the other three contributions on the same
    # scale. [ASSUMPTION], same as every other scale-mapping constant here.
    lifecycle_contribution = _clamp((lifecycle_multiplier - 0.4) / (1.15 - 0.4) * 100)

    demand_signal = _clamp(
        params["opportunity_weight"] * opportunity_contribution
        + params["search_volume_growth_weight"] * search_volume_contribution
        + params["category_popularity_weight"] * category_contribution
        + params["lifecycle_weight"] * lifecycle_contribution
    )

    return demand_signal, {
        "opportunity_contribution": opportunity_contribution,
        "search_volume_contribution": search_volume_contribution,
        "category_contribution": category_contribution,
        "lifecycle_contribution": lifecycle_contribution,
    }


async def _upsert_signal(
    db, product_id: uuid.UUID, trend_id: uuid.UUID | None, organization_id: uuid.UUID, demand_signal: float,
    signal_level: str, contributions: dict, confidence: float, rules_version: str,
) -> uuid.UUID:
    """Manual SELECT-then-UPDATE-or-INSERT, not `ON CONFLICT` — copied from
    apps/api's purchase_recommendation.py::_upsert_purchase_recommendation
    for the same reason its own comment doesn't need to state but this one
    does: Postgres never treats two NULLs as equal for a UNIQUE constraint,
    so `ON CONFLICT (product_id, trend_id)` silently fails to dedupe the
    trend_id IS NULL rows (the category/neutral_prior fallback cases) —
    every weekly run would INSERT a fresh duplicate instead of updating the
    existing one. The sibling table has the identical nullable-trend_id
    shape and already solved this the same way.
    """
    trend_filter = product_demand_signals.c.trend_id.is_(None) if trend_id is None else product_demand_signals.c.trend_id == trend_id
    existing = (
        await db.execute(
            select(product_demand_signals.c.id).where(
                product_demand_signals.c.product_id == product_id, trend_filter
            )
        )
    ).first()

    if existing is not None:
        await db.execute(
            product_demand_signals.update()
            .where(product_demand_signals.c.id == existing.id)
            .values(
                demand_signal=demand_signal,
                signal_level=signal_level,
                confidence=confidence,
                forecast_rules_version=rules_version,
                computed_at=func.now(),
                **contributions,
            )
        )
        return existing.id

    return await db.scalar(
        product_demand_signals.insert().returning(product_demand_signals.c.id).values(
            product_id=product_id,
            trend_id=trend_id,
            organization_id=organization_id,
            demand_signal=demand_signal,
            signal_level=signal_level,
            confidence=confidence,
            forecast_rules_version=rules_version,
            **contributions,
        )
    )


async def _snapshot_signal(
    db, signal_id: uuid.UUID, product_id: uuid.UUID, trend_id: uuid.UUID, organization_id: uuid.UUID,
    demand_signal: float, confidence: float, rules_version: str,
) -> None:
    """Append this run's product-level prediction to demand_signal_snapshots
    (migration 0036). _upsert_signal above overwrites product_demand_signals
    every week, so without this there is no record of what was predicted
    last week to score against what then sold — forecast_outcomes was never
    written for exactly that reason. A same-day re-run keeps the first
    snapshot rather than rewriting history.
    """
    await db.execute(
        pg_insert(demand_signal_snapshots)
        .values(
            organization_id=organization_id,
            product_id=product_id,
            trend_id=trend_id,
            product_demand_signal_id=signal_id,
            demand_signal=demand_signal,
            confidence=confidence,
            forecast_rules_version=rules_version,
            snapshot_date=datetime.now(timezone.utc).date(),
        )
        .on_conflict_do_nothing(constraint="uq_demand_signal_snapshots_product_trend_date")
    )


async def _compute_org(organization_id: str, rules_version: str, params: dict) -> dict:
    org_uuid = uuid.UUID(organization_id)
    demand_params = params["demand_signal"]

    async with session() as db:
        await set_tenant(db, org_uuid)

        org_products = (
            await db.execute(
                select(products.c.id, products.c.name, products.c.category).where(
                    products.c.organization_id == org_uuid, products.c.status == "active"
                )
            )
        ).all()

        product_level, category_level, neutral_level = 0, 0, 0

        for product_id, product_name, category in org_products:
            mappings = (
                await db.execute(
                    select(trend_product_mapping.c.trend_id, trend_product_mapping.c.match_score).where(
                        trend_product_mapping.c.product_id == product_id,
                        trend_product_mapping.c.organization_id == org_uuid,
                    )
                )
            ).all()

            if mappings:
                for trend_id, match_score in mappings:
                    trend_row = (
                        await db.execute(select(trends.c.lifecycle_stage).where(trends.c.id == trend_id))
                    ).first()
                    lifecycle_stage = trend_row.lifecycle_stage if trend_row else None

                    score_row = (
                        await db.execute(
                            select(trend_relevance_scores.c.opportunity)
                            .where(
                                trend_relevance_scores.c.trend_id == trend_id,
                                trend_relevance_scores.c.organization_id == org_uuid,
                            )
                            .order_by(trend_relevance_scores.c.computed_at.desc())
                            .limit(1)
                        )
                    ).first()
                    opportunity = float(score_row.opportunity) if score_row and score_row.opportunity is not None else None

                    # §2's "product" tier should use the product's OWN
                    # search signal, not just its category's — before this,
                    # every tier (including this one) fed the formula
                    # identical category-level keywords, so a real trend
                    # mapping bought no extra fidelity over the plain
                    # category fallback below. product_keyword_refresh (a
                    # separate weekly job, run earlier in the beat
                    # schedule) keeps this keyword's cache warm; a cache
                    # miss here still degrades gracefully to category-level
                    # growth via get_search_volume's own "no signal, not an
                    # error" contract.
                    product_keyword = keyword_for_product(product_name)
                    category_keywords = keywords_for_category(category)
                    lookup_keywords = ([product_keyword] if product_keyword else []) + category_keywords
                    volumes = await get_search_volume(lookup_keywords) if lookup_keywords else {}

                    product_growth = (
                        volumes.get(product_keyword, {}).get("search_volume_growth_pct") if product_keyword else None
                    )
                    if product_growth is not None:
                        search_volume_growth_pct = product_growth
                    else:
                        growth_values = [
                            volumes[k]["search_volume_growth_pct"]
                            for k in category_keywords
                            if k in volumes and volumes[k]["search_volume_growth_pct"] is not None
                        ]
                        search_volume_growth_pct = sum(growth_values) / len(growth_values) if growth_values else None

                    category_signal = await _latest_category_signal(category)
                    category_popularity = category_signal["popularity_score"] if category_signal else None

                    demand_signal, contributions = _demand_signal_formula(
                        opportunity, search_volume_growth_pct, category_popularity, lifecycle_stage, demand_params
                    )
                    # Attenuate by mapping strength, same instinct as
                    # purchase_recommendation.py's own match_score scaling —
                    # a weak secondary mapping's signal shouldn't carry the
                    # same weight as a strong primary one.
                    demand_signal = _clamp(NEUTRAL_PRIOR + (demand_signal - NEUTRAL_PRIOR) * float(match_score))
                    confidence = 100.0 if opportunity is not None else 60.0

                    signal_id = await _upsert_signal(
                        db, product_id, trend_id, org_uuid, demand_signal, "product", contributions, confidence, rules_version,
                    )
                    await _snapshot_signal(
                        db, signal_id, product_id, trend_id, org_uuid, demand_signal, confidence, rules_version,
                    )
                    product_level += 1
            else:
                category_signal = await _latest_category_signal(category)
                if category_signal is not None:
                    demand_signal = category_signal["popularity_score"]
                    contributions = {
                        "opportunity_contribution": None,
                        "search_volume_contribution": category_signal["search_volume_contribution"],
                        "category_contribution": category_signal["popularity_score"],
                        "lifecycle_contribution": None,
                    }
                    await _upsert_signal(
                        db, product_id, None, org_uuid, demand_signal, "category", contributions, 50.0, rules_version,
                    )
                    category_level += 1
                else:
                    contributions = {
                        "opportunity_contribution": None,
                        "search_volume_contribution": None,
                        "category_contribution": None,
                        "lifecycle_contribution": None,
                    }
                    await _upsert_signal(
                        db, product_id, None, org_uuid, NEUTRAL_PRIOR, "neutral_prior", contributions,
                        NEUTRAL_PRIOR_CONFIDENCE, rules_version,
                    )
                    neutral_level += 1

        await db.commit()

    return {"product_level": product_level, "category_level": category_level, "neutral_prior_level": neutral_level}


@track_job("demand_signal_computation")
async def run_demand_signal_computation() -> dict:
    rules_version, params = await _active_forecast_rules()
    org_ids = await _all_org_ids()

    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _compute_org(org_id, rules_version, params)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, same §12 job-table convention
            results[org_id] = {"error": str(exc)}
            failed += 1

    return {"organizations": len(org_ids), "failed": failed, "forecast_rules_version": rules_version, "results": results}


def run_demand_signal_computation_sync() -> dict:
    return asyncio.run(run_demand_signal_computation())
