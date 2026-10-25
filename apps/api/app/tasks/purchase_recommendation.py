"""Celery task: Addendum §42's Inventory-Aware Purchase Recommendations —
computes a recommended purchase quantity for every product a client has
given stock/sell-through data for, one row per active trend_product_mapping
plus one routine (trend_id=NULL) row per product with no active mapping
at all (§42.5).

Runs after score_opportunities in the 2h-staggered chain (app/worker.py) —
it reads that cycle's freshly-computed TrendRelevanceScore.opportunity,
same dependency reasoning as opportunity.py reading relevance.py's output.
A trend freshly mapped this same cycle whose opportunity hasn't been
scored yet is simply skipped until the next run (§42's own "graceful
degradation" spirit, same as compute_lifecycle's "skip trend on
insufficient data").

Reads the active scoring_rules version's "purchase_recommendation"
section (migration 0023, v3) — required, no fallback, same convention as
opportunity.py's other required sections (a missing section is a
malformed published version, not a normal runtime case).

Runs per-org, same reasoning as app/tasks/opportunity.py and
app/tasks/relevance.py: everything here is inherently per-org (a
product's inventory and its mapped trends' opportunity scores are both
that org's data).

§42.6 edge cases handled here:
  - product missing current_stock/avg_weekly_sell_through/lead_time_days
    -> skipped entirely, no row written (mirrors BR-014's pattern).
  - opportunity exists but demand_uplift_multiplier < trend_driven_threshold
    -> still written, trend_driven=False, "routine reorder" framing.
  - no active mapping at all (or only retired trends) -> one routine row,
    trend_id NULL.
  - MOQ larger than projected demand -> recommended_qty still rounds up
    to one full MOQ (BR-020), never silently reduced.
  - a row this run neither writes nor keeps (trend retired or unmapped,
    inventory incomplete, routine row superseded by a trend) -> deleted, so
    the buy list's "biggest ask" never picks up an old quantity.

Sprint 12 (docs/FORECASTING_ENGINE_PLAN.md) adds one more input, applied
after the §42.2 multiplier above: apps/forecasting-engine's
product_demand_signals row for this (product, trend), if one exists —
see _apply_external_market_adjustment's own docstring for why only its
search_volume/category contributions are blended in, not the whole
DemandSignal score (double-counting the opportunity input otherwise).
Entirely optional: no forecast_rules row, or no signal computed yet for
this pair, leaves the multiplier exactly as Sprint 11 computed it.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from statistics import NormalDist
from datetime import datetime, timezone

from sqlalchemy import delete, select

from app.db import fresh_worker_session, set_tenant
from app.market_trend import readings_for, restock_multiplier, search_keyword
from app.demand_forecast import HORIZON
from app.product_forecasts import forecast_product, load_inputs, load_search_series
from app.purchase_orders import counted_on_order, open_orders_by_product
from app.jobs import track_job
from app.org_status import active_organization_ids
from app.models import (
    ForecastRule,
    Organization,
    Product,
    ProductDemandSignal,
    ProductInventory,
    PurchaseRecommendation,
    ScoringRule,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
)
from app.worker import celery_app


@celery_app.task(name="app.tasks.purchase_recommendation.compute_purchase_recommendations_task")
def compute_purchase_recommendations_task() -> dict:
    return asyncio.run(_compute_all_orgs())


@track_job("compute_purchase_recommendations")
async def _compute_all_orgs() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(active_organization_ids())).scalars().all()]
    active_rule, external_adjustment_params = await _active_rules()

    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _compute_org(
                org_id, active_rule.version, active_rule.params_json, external_adjustment_params
            )
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, per §12's job table
            results[org_id] = {"error": str(exc)}
            failed += 1
    return {"organizations": len(org_ids), "failed": failed, "results": results}


async def recompute_products(organization_id: uuid.UUID, product_ids: list[uuid.UUID]) -> dict:
    """These products' recommendations now, not at the next 2-hourly run: after an order is marked placed, received or
    cancelled the Buy List must show the quantity that follows from it at once."""
    active_rule, external_adjustment_params = await _active_rules()
    return await _compute_org(str(organization_id), active_rule.version, active_rule.params_json, external_adjustment_params, product_ids)


async def _active_rules() -> tuple[ScoringRule, dict | None]:
    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        if active_rule is None:
            raise RuntimeError("No active scoring_rules version — BR-018 requires one at all times")
        # Sprint 12 — optional, not required like scoring_rules above:
        # apps/forecasting-engine's product_demand_signals table (and the
        # migration that seeds this) can predate this code running, but a
        # deployment that hasn't run migration 0025 yet, or has it disabled,
        # must not break purchase recommendations over a feature that's
        # purely additive. None here means "compute exactly as before
        # Sprint 12" (see _external_market_adjustment's own docstring).
        active_forecast_rule = await db.scalar(select(ForecastRule).where(ForecastRule.active.is_(True)))
        external_adjustment_params = (
            active_forecast_rule.params_json.get("purchase_recommendation_external_adjustment")
            if active_forecast_rule
            else None
        )
    return active_rule, external_adjustment_params


async def _compute_org(
    organization_id: str, rules_version: str, params: dict, external_adjustment_params: dict | None,
    product_ids: list[uuid.UUID] | None = None,
) -> dict:
    """Every product of the organization, or only `product_ids` (recompute_products)."""
    pr_params = params["purchase_recommendation"]
    band_uplift_params = pr_params["band_uplift"]
    lifecycle_adjustment = pr_params["lifecycle_adjustment"]
    trend_window_weeks = pr_params["trend_window_weeks"]
    trend_driven_threshold = pr_params["trend_driven_threshold"]
    # Rule versions without the flag (v3) keep the original quantity maths.
    lead_time_aware = bool(pr_params.get("lead_time_aware", False))
    # Google Trends market-trend multiplier (v3.1+): None leaves the maths unchanged.
    market_trend_params = pr_params.get("market_trend")
    # v3.1+: with both a typed rate and enough sales history, use what they really sell (see _choose_rate).
    prefer_sales_rate = bool(pr_params.get("prefer_sales_rate", False))
    # v3.1+: don't multiply a sales rate by a lift it already shows (see _lift_already_in_sales).
    net_of_sales_lift = bool(pr_params.get("net_of_sales_lift", False))
    # v3.2+: demand from the forecast's own weeks, and safety stock for a service level from its range (see _forecast_demand).
    forecast_shape = bool(pr_params.get("forecast_shape", False))
    service_level = pr_params.get("service_level")

    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        org_uuid = uuid.UUID(organization_id)

        inventory_query = select(ProductInventory).where(ProductInventory.organization_id == org_uuid)
        if product_ids is not None:
            inventory_query = inventory_query.where(ProductInventory.product_id.in_(product_ids))
        inventories = (await db.execute(inventory_query)).scalars().all()
        # Units already ordered and on the way count toward the stock position (app/purchase_orders.py).
        open_orders = await open_orders_by_product(db, [i.product_id for i in inventories])
        today = datetime.now(timezone.utc).date()

        # product_id -> Google Trends score, for the products that have a fresh reading.
        market_scores: dict[uuid.UUID, float] = {}
        if market_trend_params:
            products = (
                await db.execute(select(Product).where(Product.id.in_([i.product_id for i in inventories])))
            ).scalars().all()
            readings = await readings_for(
                db, [k for k in (search_keyword(p) for p in products) if k], market_trend_params["max_age_days"]
            )
            market_scores = {p.id: float(readings[k].score) for p in products if (k := search_keyword(p)) in readings}

        # What each product really sells, from the client's own orders (app/demand_forecast.py): loaded once, with the search
        # series the search-seasons method shapes it by.
        sales_rows, stockouts = await load_inputs(db, [i.product_id for i in inventories])
        search = await load_search_series(
            db, (await db.execute(select(Product).where(Product.id.in_([i.product_id for i in inventories])))).scalars().all()
        ) if inventories else {}

        # The rows from earlier runs. Any this run neither writes nor keeps is stale (its trend retired or unmapped, the
        # product's stock or rate gone, a routine row once a trend took over) and is deleted below: the buy list takes
        # the biggest ask among a product's rows, so a stale one would keep asking for an old quantity.
        existing_query = select(PurchaseRecommendation.id, PurchaseRecommendation.product_id, PurchaseRecommendation.trend_id).where(
            PurchaseRecommendation.organization_id == org_uuid
        )
        if product_ids is not None:
            existing_query = existing_query.where(PurchaseRecommendation.product_id.in_(product_ids))
        existing = {(product_id, trend_id): row_id for row_id, product_id, trend_id in (await db.execute(existing_query)).all()}
        keep: set[tuple[uuid.UUID, uuid.UUID | None]] = set()

        trend_driven_written, routine_written, skipped_incomplete = 0, 0, 0
        for inv in inventories:
            # §42.1: current_stock, a weekly sales rate and lead_time_days are the three "Required" inputs — missing
            # any one means this product's purchase panel stays hidden this cycle (§42.6). The rate is the typed
            # avg_weekly_sell_through or, when there is none (or the rule prefers it), computed from their sales.
            # The days an order must cover: the cover window, plus the lead time when the rule is lead-time aware.
            demand_weeks = trend_window_weeks + ((inv.lead_time_days or 0) / 7 if lead_time_aware else 0)
            horizon = max(HORIZON, math.ceil(demand_weeks)) if forecast_shape else HORIZON
            forecast = forecast_product(sales_rows, stockouts, inv.product_id, horizon=horizon, search=search)
            weekly_rate, rate_source = _choose_rate(inv.avg_weekly_sell_through, forecast, prefer_sales_rate)
            if inv.current_stock is None or weekly_rate is None or inv.lead_time_days is None:
                skipped_incomplete += 1
                continue
            # v3.1+: a rate from their sales already carries the lift that has happened; the uplift adds only the rest.
            lift_in_rate = _lift_already_in_sales(forecast) if net_of_sales_lift and rate_source == "sales" else 1.0
            on_order = counted_on_order(open_orders.get(inv.product_id, []), inv.stock_as_of, today)
            # v3.2+, for a rate from sales: the forecast's own weeks and its spread (None keeps the flat rate and safety days).
            shaped = dict(
                forecast_total=_forecast_demand(forecast, demand_weeks) if forecast_shape and rate_source == "sales" else None,
                safety_units=_service_safety(forecast, inv.lead_time_days / 7, float(service_level)) if service_level and rate_source == "sales" else None,
            )

            mappings = (
                (
                    await db.execute(
                        select(TrendProductMapping).where(
                            TrendProductMapping.product_id == inv.product_id,
                            TrendProductMapping.organization_id == org_uuid,
                        )
                    )
                )
                .scalars()
                .all()
            )

            trend_rows = 0
            for mapping in mappings:
                trend = await db.get(Trend, mapping.trend_id)
                if trend is None or trend.status == "merged":
                    continue

                score_row = await db.scalar(
                    select(TrendRelevanceScore)
                    .where(
                        TrendRelevanceScore.trend_id == trend.id,
                        TrendRelevanceScore.organization_id == org_uuid,
                    )
                    .order_by(TrendRelevanceScore.computed_at.desc())
                    .limit(1)
                )
                if score_row is None or score_row.opportunity is None:
                    # Not scored yet this cycle (e.g. mapping created after
                    # score_opportunities already ran) — pick it up next run;
                    # its row from an earlier run, if any, stands until then.
                    keep.add((inv.product_id, trend.id))
                    continue

                demand_uplift_multiplier = _demand_uplift_multiplier(
                    opportunity=score_row.opportunity,
                    lifecycle_stage=trend.lifecycle_stage,
                    match_score=mapping.match_score,
                    band_uplift_params=band_uplift_params,
                    lifecycle_adjustment=lifecycle_adjustment,
                )

                if market_trend_params and inv.product_id in market_scores:
                    # The product's own Google Trends reading supersedes the engine's
                    # keyword-volume blend below, so search growth is not counted twice.
                    demand_uplift_multiplier = max(
                        1.0, demand_uplift_multiplier * restock_multiplier(market_scores[inv.product_id], market_trend_params)
                    )
                elif external_adjustment_params is not None:
                    demand_signal_row = await db.scalar(
                        select(ProductDemandSignal).where(
                            ProductDemandSignal.product_id == inv.product_id,
                            ProductDemandSignal.trend_id == trend.id,
                        )
                    )
                    demand_uplift_multiplier = _apply_external_market_adjustment(
                        demand_uplift_multiplier, demand_signal_row, external_adjustment_params
                    )

                rec = _compute_recommendation(
                    inv, demand_uplift_multiplier=_net_of_lift(demand_uplift_multiplier, lift_in_rate),
                    trend_window_weeks=trend_window_weeks, trend_driven_threshold=trend_driven_threshold,
                    lead_time_aware=lead_time_aware, weekly_rate=weekly_rate, rate_source=rate_source, on_order=on_order, **shaped,
                )
                await _upsert_purchase_recommendation(db, inv.product_id, trend.id, org_uuid, rec, rules_version)
                keep.add((inv.product_id, trend.id))
                trend_driven_written += 1
                trend_rows += 1

            if trend_rows == 0:
                # §42.5/§42.6: "no active opportunity for a product at all
                # -> routine baseline reorder logic only, with no trend
                # attribution." Also when every mapped trend was retired.
                routine_uplift = 1.0
                if market_trend_params and inv.product_id in market_scores:
                    # No detected trend, but the product's own search interest still counts.
                    routine_uplift = max(1.0, restock_multiplier(market_scores[inv.product_id], market_trend_params))
                rec = _compute_recommendation(
                    inv, demand_uplift_multiplier=_net_of_lift(routine_uplift, lift_in_rate),
                    trend_window_weeks=trend_window_weeks, trend_driven_threshold=trend_driven_threshold,
                    lead_time_aware=lead_time_aware, weekly_rate=weekly_rate, rate_source=rate_source, on_order=on_order, **shaped,
                )
                await _upsert_purchase_recommendation(db, inv.product_id, None, org_uuid, rec, rules_version)
                keep.add((inv.product_id, None))
                routine_written += 1

        stale_ids = [row_id for key, row_id in existing.items() if key not in keep]
        if stale_ids:
            await db.execute(delete(PurchaseRecommendation).where(PurchaseRecommendation.id.in_(stale_ids)))

        await db.commit()
        return {
            "trend_driven_recommendations": trend_driven_written,
            "routine_recommendations": routine_written,
            "skipped_incomplete_inventory": skipped_incomplete,
            "stale_recommendations_removed": len(stale_ids),
            "scoring_rules_version": rules_version,
        }


# --- §42.2 formula --------------------------------------------------------


def _band_uplift(opportunity: float, band_uplift_params: dict) -> float:
    """§42.2 step 1's band_uplift lookup — thresholds, not a dict key,
    since JSON object keys can't be numeric (params_json stores them as
    the strings "80"/"55"/"30").
    """
    if opportunity >= 80:
        return band_uplift_params["80"]
    if opportunity >= 55:
        return band_uplift_params["55"]
    if opportunity >= 30:
        return band_uplift_params["30"]
    return band_uplift_params["default"]


def _demand_uplift_multiplier(
    opportunity: float, lifecycle_stage: str | None, match_score: float, band_uplift_params: dict,
    lifecycle_adjustment: dict,
) -> float:
    band = _band_uplift(opportunity, band_uplift_params)
    # Unknown/null lifecycle_stage (compute_lifecycle hasn't run yet) ->
    # neutral 1.0, same convention as opportunity.py's timing_multiplier.get(...).
    adjustment = lifecycle_adjustment.get(lifecycle_stage, 1.0)
    raw_delta = (band * adjustment) - 1
    # Attenuate by how strongly THIS product maps to the trend — a weak
    # secondary mapping shouldn't get the same uplift as a strong primary one.
    scaled_delta = raw_delta * match_score
    # §42.2: "never recommend buying less because of a trend."
    return max(1.0, 1 + scaled_delta)


def _apply_external_market_adjustment(
    demand_uplift_multiplier: float, demand_signal_row: "ProductDemandSignal | None", params: dict,
) -> float:
    """Sprint 12 (docs/FORECASTING_ENGINE_PLAN.md §5) — "wire it into the
    existing purchase_recommendation.py as an additional input."

    Deliberately blends only search_volume_contribution and
    category_contribution, NOT the DemandSignal's own opportunity_contribution
    or the DemandSignal score itself — that opportunity input is the exact
    same TrendRelevanceScore.opportunity this function's caller already
    read and fed into demand_uplift_multiplier above. Blending the whole
    DemandSignal score in here too would double-count it. What this
    genuinely ADDS is the external market signal (DataForSEO search-volume
    growth + category popularity) DemandSignal computed that
    purchase_recommendation.py has no other way to see.

    Neutral (both contributions at 50, or no signal row/product-level
    signal yet) -> 1.0, no change from Sprint 11 behavior. Capped to
    [min_multiplier, max_multiplier] so external market noise can never
    dominate the internal, trend-relevance-driven multiplier it's
    layered onto. The final `max(1.0, ...)` re-asserts §42.2's own
    "never recommend buying less because of a trend" floor, which
    multiplying by an adjustment below 1.0 could otherwise violate.
    """
    if demand_signal_row is None:
        return demand_uplift_multiplier

    search_volume = float(demand_signal_row.search_volume_contribution) if demand_signal_row.search_volume_contribution is not None else 50.0
    category = float(demand_signal_row.category_contribution) if demand_signal_row.category_contribution is not None else 50.0
    external_signal = (search_volume + category) / 2  # 0-100, 50 = neutral

    weight = params["weight"]
    raw_adjustment = 1 + weight * (external_signal - 50) / 50
    adjustment = max(params["min_multiplier"], min(params["max_multiplier"], raw_adjustment))

    return max(1.0, demand_uplift_multiplier * adjustment)


# A sales rate's lift is measured against the clean weeks before its latest LIFT_RECENT_WEEKS, up to LIFT_REFERENCE_WEEKS of them.
LIFT_RECENT_WEEKS = 4
LIFT_REFERENCE_WEEKS = 12


def _lift_already_in_sales(forecast: dict | None) -> float:
    """How far a rate taken from sales (the forecast's baseline_weekly) already runs above the product's earlier level:
    1.0 when it does not, or when there is too little history to tell. A trend or a search surge that has already lifted
    sales is in that rate, so multiplying the rate by the full uplift would count the same demand twice."""
    if not forecast or forecast.get("state") != "ready":
        return 1.0
    clean = [float(h["clean"]) for h in forecast.get("history", [])]
    reference = clean[-(LIFT_RECENT_WEEKS + LIFT_REFERENCE_WEEKS):-LIFT_RECENT_WEEKS]
    if len(reference) < LIFT_RECENT_WEEKS:
        return 1.0
    level = sum(reference) / len(reference)
    if level <= 0:
        return 1.0
    return max(1.0, float(forecast["baseline_weekly"]) / level)


def _net_of_lift(multiplier: float, lift_in_rate: float) -> float:
    """The uplift left once the lift already in the rate is taken out, never below 1.0 (§42.2: never buy less because of a
    trend). 1.6 on a rate already running 1.25x its earlier level becomes 1.28; on one running 2x it becomes 1.0."""
    return max(1.0, multiplier / max(1.0, lift_in_rate))


def _choose_rate(typed, forecast: dict | None, prefer_sales: bool) -> tuple[float | None, str | None]:
    """(weekly sales rate, where it came from). `typed` is the avg weekly sell-through the client entered, `forecast`
    the product's forecast from their sales (app/demand_forecast.py). The sales rate needs enough history to be ready.
    With no typed rate the sales rate is always used. With both, only a rule version that says prefer_sales_rate (v3.1)
    uses the sales rate, so an unpublished rule never changes anyone's quantities (BR-018)."""
    sales = float(forecast["baseline_weekly"]) if forecast and forecast.get("state") == "ready" else None
    if sales is not None and (typed is None or prefer_sales):
        return sales, "sales"
    if typed is not None:
        return float(typed), "typed"
    return None, None


def _forecast_demand(forecast: dict | None, weeks: float) -> float | None:
    """v3.2: the forecast's own weekly units added up over `weeks` (whole weeks, then the part of the next one; past the
    forecast's last week its last value carries on). None without a ready forecast. Unlike one flat rate times the weeks, a
    ramp or a slide the forecast sees is in the total."""
    if not forecast or forecast.get("state") != "ready" or not forecast.get("forecast"):
        return None
    units = [float(p["units"]) for p in forecast["forecast"]]
    total, left, i = 0.0, weeks, 0
    while left > 0:
        total += (units[i] if i < len(units) else units[-1]) * min(1.0, left)
        left -= 1
        i += 1
    return total


# The forecast's range is its 10th to 90th percentile: that is 2 x 1.2816 standard deviations of a normal miss.
_P10_P90_SIGMAS = 2 * 1.2816


def _service_safety(forecast: dict | None, lead_weeks: float, service_level: float) -> int | None:
    """v3.2: safety stock that covers demand above the forecast `service_level` of the time, over the lead time plus the
    week until the next review (the buy list is weekly): z x the forecast's one-week spread x sqrt(those weeks). The spread
    comes from the forecast's own measured range for its first week (app/demand_forecast.py). None without a ready forecast,
    so the product keeps its safety days."""
    if not forecast or forecast.get("state") != "ready" or not forecast.get("forecast"):
        return None
    first = forecast["forecast"][0]
    sigma = max(0.0, (float(first["high"]) - float(first["low"])) / _P10_P90_SIGMAS)
    z = NormalDist().inv_cdf(min(max(service_level, 0.5), 0.999))
    return max(0, round(z * sigma * math.sqrt(max(lead_weeks, 0) + 1)))


def _compute_recommendation(
    inv: ProductInventory, demand_uplift_multiplier: float, trend_window_weeks: int, trend_driven_threshold: float,
    lead_time_aware: bool = False, weekly_rate: float | None = None, rate_source: str = "typed", on_order: int = 0,
    forecast_total: float | None = None, safety_units: int | None = None,
) -> dict:
    """§42.2 steps 2-4. `inv` supplies current_stock/avg_weekly_sell_through/
    lead_time_days/safety_stock_days/moq — caller already checked the
    first three are non-null (§42.6). `on_order`: units already ordered and
    on the way (app/purchase_orders.py); quantity and risk both work from the
    stock position, on hand plus on order, so an order placed last week is
    not asked for again. `forecast_total` (v3.2): the forecast's own demand
    over the days the order covers, used instead of rate x weeks;
    `safety_units` (v3.2): safety stock for a service level, used instead of
    the safety days.
    """
    current_stock = inv.current_stock + on_order
    avg_weekly_sell_through = float(weekly_rate if weekly_rate is not None else inv.avg_weekly_sell_through)
    lead_time_weeks = inv.lead_time_days / 7
    safety_stock_units = safety_units if safety_units is not None else round((inv.safety_stock_days / 7) * avg_weekly_sell_through)
    # Lead-time aware: the order only lands lead_time_days from now, so it
    # must also cover what sells while it is on the water (order-up-to level
    # = demand over lead time + cover window + safety, minus stock on hand).
    # Otherwise the quantity covers the window alone and arrives late.
    demand_weeks = trend_window_weeks + (lead_time_weeks if lead_time_aware else 0)
    base_demand = forecast_total if forecast_total is not None else avg_weekly_sell_through * demand_weeks
    projected_demand_units = round(base_demand * demand_uplift_multiplier)

    adjusted_demand_rate = avg_weekly_sell_through * demand_uplift_multiplier
    adjusted_coverage_weeks = current_stock / adjusted_demand_rate if adjusted_demand_rate > 0 else float("inf")

    raw_qty = max(0, projected_demand_units + safety_stock_units - current_stock)
    # BR-020: always MOQ-rounded, never a raw unorderable number.
    recommended_qty = math.ceil(raw_qty / inv.moq) * inv.moq if inv.moq > 0 else raw_qty

    # §42.2 step 4 — BR-021: computed independently of recommended_qty.
    if adjusted_coverage_weeks < lead_time_weeks:
        risk_level = "CRITICAL"
    elif adjusted_coverage_weeks < lead_time_weeks + inv.safety_stock_days / 7:
        risk_level = "WARNING"
    else:
        risk_level = "OK"

    return {
        "demand_uplift_multiplier": demand_uplift_multiplier,
        "projected_demand_units": projected_demand_units,
        "safety_stock_units": safety_stock_units,
        "recommended_qty": recommended_qty,
        "risk_level": risk_level,
        "rate_source": rate_source,
        "weekly_rate": round(avg_weekly_sell_through, 2),
        "on_order": on_order,
        # BR-019: below-threshold multipliers (including the routine 1.0
        # case) render as a routine reorder, not a trend-driven one.
        "trend_driven": demand_uplift_multiplier >= trend_driven_threshold,
    }


async def _upsert_purchase_recommendation(
    db, product_id: uuid.UUID, trend_id: uuid.UUID | None, org_uuid: uuid.UUID, rec: dict, rules_version: str,
) -> None:
    trend_filter = PurchaseRecommendation.trend_id.is_(None) if trend_id is None else PurchaseRecommendation.trend_id == trend_id
    existing = await db.scalar(
        select(PurchaseRecommendation).where(PurchaseRecommendation.product_id == product_id, trend_filter)
    )
    if existing is not None:
        existing.demand_uplift_multiplier = rec["demand_uplift_multiplier"]
        existing.projected_demand_units = rec["projected_demand_units"]
        existing.safety_stock_units = rec["safety_stock_units"]
        existing.recommended_qty = rec["recommended_qty"]
        existing.risk_level = rec["risk_level"]
        existing.rate_source = rec["rate_source"]
        existing.weekly_rate = rec["weekly_rate"]
        existing.on_order = rec["on_order"]
        existing.trend_driven = rec["trend_driven"]
        existing.scoring_rules_version = rules_version
        existing.computed_at = datetime.now(timezone.utc)
        await db.flush()
        return
    db.add(
        PurchaseRecommendation(
            product_id=product_id,
            trend_id=trend_id,
            organization_id=org_uuid,
            scoring_rules_version=rules_version,
            **rec,
        )
    )
    await db.flush()
