"""Demand forecast, accuracy and the weekly buy list, from the client's own sales (docs/ARTICLE_GAP_ANALYSIS.md).

  GET    /products/{id}/forecast            the forecast for one product, how well it has done, and what sits on top
  POST   /products/{id}/stockouts           mark days the product was out of stock (editors)
  DELETE /products/{id}/stockouts/{sid}
  GET    /forecast/accuracy                 how the forecasts are doing across the catalogue, and forecast vs actual
  GET    /buy-list                          what to order, how many, and by when
  GET    /buy-list/export.csv               the same as a spreadsheet for the weekly purchase order
  GET    /buy-list/budget?amount=           what to order with a set amount, most urgent first (app/budget_plan.py)
  POST   /buy-list/{product_id}/override    change a quantity, with the reason (editors); kept for later review
  GET    /buy-list/overrides                past changes and whether they beat the recommendation

Advisory only: nothing here places an order."""

import csv
import io
import re
import uuid
from datetime import date, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.csv_safe import cell
from app.db import get_db
from app.market_watchlist import WATCH_STATUS
from app.models import (
    DemandEvent,
    ForecastWeekOutcome,
    InventorySnapshot,
    Organization,
    Product,
    ProductForecast,
    ProductInventory,
    ProductStockout,
    PurchaseOverride,
    PurchaseRecommendation,
    PurchaseRecommendationOutcome,
    PurchaseRecommendationSnapshot,
    ScoringRule,
    StockoutDismissal,
    Trend,
)
from app.outcome_ledger import best_recommendation as _best_recommendation
from app.outcome_ledger import scored_rows
from app.outcomes import SETTLE_DAYS, forecast_scorecard, needed_units, recommendation_scorecard
from app.budget_plan import fit_to_budget
from app.lookalikes import pick_lookalikes
from app.market_trend import search_keyword
from app.pricing_markets import HOME
from app.product_forecasts import (
    forecast_product,
    launch_forecast,
    load_inputs,
    load_search_series,
    lookalike_meta,
    reconcile,
    sales_coverage,
    today_utc,
)
from app.purchase_orders import counted_on_order, open_orders_by_product
from app.stock import STALE_AFTER_DAYS, stock_age_days
from app.stockout_detect import suggest_stockouts
from app.warning_outcomes import judge, warning_scorecard

router = APIRouter(tags=["forecast"])

MAX_STOCKOUT_DAYS = 400
URGENCY_ORDER = {"now": 0, "this_week": 1, "this_month": 2, "later": 3, "none": 4}
RISK_ORDER = {"CRITICAL": 0, "WARNING": 1, "OK": 2}


# --- one product ------------------------------------------------------------------------------------------


class StockoutOut(BaseModel):
    id: uuid.UUID
    start_date: date
    end_date: date | None
    note: str | None


class ProductForecastResponse(BaseModel):
    product_id: uuid.UUID
    state: str  # ready | insufficient | stale
    weeks_of_history: int
    min_weeks: int
    weeks_needed: int | None = None
    age_days: int | None = None
    data_through: str | None = None
    method: str | None = None
    baseline_weekly: float | None = None
    forecast: list[dict] = []
    history: list[dict] = []
    accuracy: dict | None = None
    quality: dict | None = None
    trend_adjustment: dict | None = None  # the trend's push on top of the baseline, shown separately
    restock: dict | None = None  # the weekly rate the restock quantity actually used, and where it came from
    typed_weekly_rate: float | None = None
    stockouts: list[StockoutOut] = []
    # Too few weeks to forecast properly: a rough look ahead from its own recent sales (never used for a restock quantity),
    # and a sense check from the client's similar products.
    early: dict | None = None
    lookalikes: list[dict] = []
    # A product with a launch date and too few weeks of its own: the weeks ahead from how its look-alikes sold after their
    # own launch (app/launch_forecast.py). Rough, never used for a restock quantity.
    launch: dict | None = None
    # Stretches with no sales that look like out-of-stock periods, for the client to confirm or dismiss.
    stockout_suggestions: list[dict] = []


async def _product(db: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await db.get(Product, product_id)
    if product is None or product.status == WATCH_STATUS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


@router.get("/products/{product_id}/forecast", response_model=ProductForecastResponse)
async def get_product_forecast(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProductForecastResponse:
    product = await _product(db, product_id)
    rows, stockout_map = await load_inputs(db, [product_id])
    result = forecast_product(rows, stockout_map, product_id, search=await load_search_series(db, [product]))
    inventory = await db.get(ProductInventory, product_id)
    recs = (await db.execute(select(PurchaseRecommendation).where(PurchaseRecommendation.product_id == product_id))).scalars().all()
    best = _best_recommendation(list(recs))

    trend_adjustment = restock = None
    if best is not None:
        multiplier = float(best.demand_uplift_multiplier)
        trend_name = await db.scalar(select(Trend.name).where(Trend.id == best.trend_id)) if best.trend_id else None
        trend_adjustment = {"multiplier": round(multiplier, 3), "trend_name": trend_name, "trend_driven": best.trend_driven}
        restock = {
            "rate_source": best.rate_source, "weekly_rate": float(best.weekly_rate) if best.weekly_rate is not None else None,
            "recommended_qty": best.recommended_qty, "risk_level": best.risk_level,
        }
    stockouts = (
        await db.execute(select(ProductStockout).where(ProductStockout.product_id == product_id).order_by(ProductStockout.start_date.desc()))
    ).scalars().all()
    today = today_utc()
    dismissed = [
        (s, e) for s, e in (await db.execute(select(StockoutDismissal.start_date, StockoutDismissal.end_date).where(StockoutDismissal.product_id == product_id))).all()
    ]
    suggestions = suggest_stockouts(rows.get(product_id, []), stockout_map.get(product_id, []), dismissed, today)
    lookalikes = await _lookalikes(db, product, today) if result.get("early") else []
    launch = await launch_forecast(db, product, today) if result["state"] == "insufficient" else None
    return ProductForecastResponse(
        product_id=product_id, **{k: v for k, v in result.items() if k in ProductForecastResponse.model_fields},
        trend_adjustment=trend_adjustment, restock=restock,
        typed_weekly_rate=float(inventory.avg_weekly_sell_through) if inventory and inventory.avg_weekly_sell_through is not None else None,
        stockouts=[StockoutOut(id=s.id, start_date=s.start_date, end_date=s.end_date, note=s.note) for s in stockouts],
        lookalikes=lookalikes, stockout_suggestions=suggestions, launch=launch,
    )


async def _lookalikes(db: AsyncSession, product: Product, today: date) -> list[dict]:
    """The client's other products most like this one, with what each sells a week now: a sense check for a product that
    is too new to forecast, never a forecast (see app/lookalikes.py)."""
    others = [p for p in (await db.execute(select(Product).where(Product.status != WATCH_STATUS, Product.id != product.id))).scalars().all()]
    picked = pick_lookalikes(lookalike_meta(product), {p.id: lookalike_meta(p) for p in others}, limit=6)
    if not picked:
        return []
    rows, stockouts = await load_inputs(db, [pid for pid, _ in picked])
    by_id = {p.id: p for p in others}
    out = []
    for pid, score in picked:
        forecast = forecast_product(rows, stockouts, pid, today)
        if forecast["state"] == "ready":
            out.append({"product_id": str(pid), "name": by_id[pid].name, "similarity": score, "weekly": round(forecast["baseline_weekly"], 1),
                        "weeks_of_history": forecast["weeks_of_history"], "search_phrase": search_keyword(by_id[pid])})
    return out[:3]


class StockoutDismissIn(BaseModel):
    start_date: date
    end_date: date


@router.post("/products/{product_id}/stockout-suggestions/dismiss", status_code=status.HTTP_201_CREATED)
async def dismiss_stockout_suggestion(
    product_id: uuid.UUID,
    payload: StockoutDismissIn,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """"That was not a stockout": the stretch is not suggested again."""
    await _product(db, product_id)
    if payload.end_date < payload.start_date or (payload.end_date - payload.start_date).days > MAX_STOCKOUT_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "That is not a valid stretch of days.")
    row = StockoutDismissal(organization_id=current_user.organization_id, product_id=product_id, start_date=payload.start_date, end_date=payload.end_date)
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()  # already dismissed: nothing to do
        return {"dismissed": True}
    await db.commit()
    return {"dismissed": True}


class StockoutIn(BaseModel):
    start_date: date
    end_date: date | None = None  # none = still out of stock
    note: str | None = Field(default=None, max_length=200)


@router.post("/products/{product_id}/stockouts", response_model=StockoutOut, status_code=status.HTTP_201_CREATED)
async def add_stockout(
    product_id: uuid.UUID,
    payload: StockoutIn,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> StockoutOut:
    await _product(db, product_id)
    today = today_utc()
    if payload.start_date > today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The out-of-stock period cannot start in the future.")
    if payload.end_date is not None and payload.end_date < payload.start_date:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The end date is before the start date.")
    if ((payload.end_date or today) - payload.start_date).days > MAX_STOCKOUT_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"An out-of-stock period can be at most {MAX_STOCKOUT_DAYS} days.")
    row = ProductStockout(
        organization_id=current_user.organization_id, product_id=product_id, start_date=payload.start_date,
        end_date=payload.end_date, note=(payload.note or "").strip() or None,
    )
    db.add(row)
    await db.flush()
    out = StockoutOut(id=row.id, start_date=row.start_date, end_date=row.end_date, note=row.note)
    await db.commit()
    return out


@router.delete("/products/{product_id}/stockouts/{stockout_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_stockout(
    product_id: uuid.UUID,
    stockout_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    row = await db.get(ProductStockout, stockout_id)
    if row is None or row.product_id != product_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Stockout not found")
    await db.delete(row)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- accuracy ------------------------------------------------------------------------------------------------


class AccuracyResponse(BaseModel):
    portfolio: dict
    products: list[dict]
    reconciliation: dict


@router.get("/forecast/accuracy", response_model=AccuracyResponse)
async def get_forecast_accuracy(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AccuracyResponse:
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
    rows, stockouts = await load_inputs(db)
    search = await load_search_series(db, products)
    entries, ready, insufficient, stale = [], 0, 0, 0
    actual = abs_err = naive_err = signed = 0.0
    for product in products:
        if product.id not in rows:
            continue
        result = forecast_product(rows, stockouts, product.id, search=search)
        entry = {"product_id": str(product.id), "product_name": product.name, "sku": product.sku, "state": result["state"], "weeks_of_history": result["weeks_of_history"]}
        if result["state"] == "ready":
            ready += 1
            a = result["accuracy"]
            entry.update(method=result["method"], wmape=a["wmape"], mape=a["mape"], bias_pct=a["bias_pct"], naive_wmape=a["naive_wmape"], improvement_pct=a["improvement_pct"], baseline_weekly=result["baseline_weekly"])
            actual += a["actual_units_checked"]
            abs_err += a["abs_error_units"]
            naive_err += a["naive_abs_error_units"]
            signed += (a["bias_pct"] or 0) / 100 * a["actual_units_checked"]
        elif result["state"] == "stale":
            stale += 1
            entry["data_through"] = result["data_through"]
        else:
            insufficient += 1
            entry["weeks_needed"] = result["weeks_needed"]
        entries.append(entry)
    entries.sort(key=lambda e: (e["state"] != "ready", -(e.get("wmape") or 0)))

    portfolio = {
        "products_with_sales": len(entries), "ready": ready, "insufficient": insufficient, "stale": stale,
        "wmape": round(abs_err / actual, 4) if actual > 0 else None,
        "naive_wmape": round(naive_err / actual, 4) if actual > 0 else None,
        "bias_pct": round(signed / actual * 100, 1) if actual > 0 else None,
        "improvement_pct": max(0, round((naive_err - abs_err) / naive_err * 100)) if naive_err > 0 else 0,
    }

    snapshots = await reconcile(db)
    by_week: dict[date, dict] = {}
    for s in snapshots:
        w = by_week.setdefault(s["week_start"], {"week_start": s["week_start"].isoformat(), "forecast": 0.0, "actual": 0, "products": 0})
        w["forecast"] += s["forecast"]
        w["actual"] += s["actual"]
        w["products"] += 1
    weeks = [{**w, "forecast": round(w["forecast"], 1)} for _, w in sorted(by_week.items())]
    total_actual = sum(w["actual"] for w in weeks)
    reconciliation = {
        "weeks": weeks,
        "wmape": round(sum(abs(s["forecast"] - s["actual"]) for s in snapshots) / total_actual, 4) if total_actual > 0 else None,
        "note": None if weeks else "Forecasts are saved every Monday. Once a saved week has passed, it appears here beside what actually sold.",
        "products": len({s["product_id"] for s in snapshots}),
    }
    return AccuracyResponse(portfolio=portfolio, products=entries, reconciliation=reconciliation)


# --- the scorecard: what we actually said, scored ------------------------------------------------------------------


SCORECARD_WEEKS = 26  # the forecast weeks and 52-week recommendation window the scorecard looks back over
# ponytail: loads the scored rows and pools them in Python (fine for hundreds of products x 26 weeks); switch to SQL
# GROUP BY (same fields) if a client ever has thousands of products.


class ScorecardResponse(BaseModel):
    forecasts: dict
    recommendations: dict
    waiting: dict
    warnings: list[dict] = []  # per demand-event kind: raised, judged, came true (app/warning_outcomes.py)


@router.get("/outcomes/scorecard", response_model=ScorecardResponse)
async def get_scorecard(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ScorecardResponse:
    """How the forecasts and restock recommendations we actually made have done, from the ledger (every weekly forecast
    and recommendation is kept and scored once, never revised). Unlike the backtest on the Forecast accuracy tab, which
    asks how the method would have done on past weeks, this is what we really said at the time."""
    today = today_utc()
    since = today - timedelta(weeks=SCORECARD_WEEKS)
    forecast_rows, rec_rows = await scored_rows(db, since, today - timedelta(weeks=52))
    o, ro, rs = ForecastWeekOutcome, PurchaseRecommendationOutcome, PurchaseRecommendationSnapshot  # for what is still waiting to be scored
    waiting_forecasts = await db.scalar(
        select(func.count()).select_from(ProductForecast).outerjoin(
            o, (o.product_id == ProductForecast.product_id) & (o.made_on == ProductForecast.made_on) & (o.week_start == ProductForecast.week_start)
        ).where(o.id.is_(None), ProductForecast.product_id.is_not(None))  # a deleted product's rows are never scored
    )
    waiting_recs = (await db.execute(
        select(rs.snapshot_date, rs.horizon_days).outerjoin(ro, ro.snapshot_id == rs.id).where(ro.id.is_(None), rs.product_id.is_not(None))
    )).all()
    next_verdict = min((d + timedelta(days=h + SETTLE_DAYS) for d, h in waiting_recs), default=None)
    first_forecast = await db.scalar(select(func.min(ProductForecast.week_start)).outerjoin(
        o, (o.product_id == ProductForecast.product_id) & (o.made_on == ProductForecast.made_on) & (o.week_start == ProductForecast.week_start)
    ).where(o.id.is_(None), ProductForecast.product_id.is_not(None)))
    return ScorecardResponse(
        warnings=await _warning_outcomes(db, since, today),
        forecasts=forecast_scorecard(forecast_rows),
        recommendations=recommendation_scorecard(rec_rows),
        waiting={
            "forecast_weeks": int(waiting_forecasts or 0),
            "first_forecast_week_to_score": None if first_forecast is None else (first_forecast + timedelta(days=6 + SETTLE_DAYS + 1)).isoformat(),
            "recommendations": len(waiting_recs),
            "next_recommendation_verdict_on": None if next_verdict is None else next_verdict.isoformat(),
        },
    )


async def _warning_outcomes(db: AsyncSession, since: date, today: date) -> list[dict]:
    """Whether the demand events of the last SCORECARD_WEEKS came true (app/warning_outcomes.py)."""
    events = (await db.execute(select(DemandEvent).where(DemandEvent.period_start >= since))).scalars().all()
    ids = list({e.product_id for e in events})
    if not ids:
        return warning_scorecard([])
    rows, stockouts = await load_inputs(db, ids)
    daily = {pid: {r["sale_date"]: r["units_sold"] - r["returned_units"] for r in rs} for pid, rs in rows.items()}
    out_days: dict[uuid.UUID, set[date]] = {}
    for pid, periods in stockouts.items():
        for start, end in periods:
            out_days.setdefault(pid, set()).update(start + timedelta(days=i) for i in range(((end or today) - start).days + 1))
    for pid, as_of in (await db.execute(
        select(InventorySnapshot.product_id, InventorySnapshot.as_of).where(InventorySnapshot.product_id.in_(ids), InventorySnapshot.on_hand <= 0)
    )).all():
        out_days.setdefault(pid, set()).add(as_of.astimezone(timezone.utc).date())
    coverage = await sales_coverage(db, today)
    return warning_scorecard([
        (e.kind, judge(e.kind, e.period_start, e.details or {}, daily.get(e.product_id, {}), coverage, out_days.get(e.product_id, set())))
        for e in events
    ])


# --- the buy list ---------------------------------------------------------------------------------------------


class OverrideIn(BaseModel):
    qty: int = Field(ge=0, le=10_000_000)
    reason: str = Field(min_length=3, max_length=200)


async def _active_window_weeks(db: AsyncSession) -> int:
    rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
    return int(rule.params_json["purchase_recommendation"]["trend_window_weeks"]) if rule else 8


def _urgency(days_until_order: int | None) -> str:
    if days_until_order is None:
        return "none"
    if days_until_order <= 0:
        return "now"
    if days_until_order <= 7:
        return "this_week"
    if days_until_order <= 30:
        return "this_month"
    return "later"


def standing_override(override: PurchaseOverride | None, best: PurchaseRecommendation, inv: ProductInventory) -> PurchaseOverride | None:
    """The client's latest changed quantity, while the recommendation it was made against still stands: the same quantity
    on the same stock on hand. Once the stock is updated or the recommendation moves, the change no longer applies and the
    new recommendation shows (the change itself is kept and judged under Your changes)."""
    if override is None or override.recommended_qty != best.recommended_qty or override.stock_at_decision != inv.current_stock:
        return None
    if override.on_order != best.on_order:  # an order placed, received or cancelled since
        return None
    return override


def _value(units: int | None, unit_cost: float | None) -> float | None:
    """Units at cost, to the cent; None when either is not known (an unknown cost is never counted as free)."""
    return None if units is None or unit_cost is None else round(units * unit_cost, 2)


def order_totals(items: list[dict]) -> dict:
    """What the orders on the list cost at the client's unit costs, and how many orders have no cost (so the total is a floor)."""
    ordering = [i for i in items if i["order_qty"] > 0]
    priced = [i["order_value"] for i in ordering if i["order_value"] is not None]
    return {"orders": len(ordering), "order_value": round(sum(priced), 2), "orders_without_cost": len(ordering) - len(priced)}


async def stock_worth(db: AsyncSession, today: date) -> dict:
    """Cash tied up in stock at cost, across every product with a stock figure (not only those on the list): on the shelf, and
    already ordered and on the way (open orders that still count, app/purchase_orders.py). Products with stock but no unit
    cost are counted, not valued."""
    rows = (await db.execute(
        select(ProductInventory).join(Product, Product.id == ProductInventory.product_id).where(Product.status != WATCH_STATUS)
    )).scalars().all()
    orders = await open_orders_by_product(db, [r.product_id for r in rows])
    stock_value = on_order_value = 0.0
    without_cost = 0
    for inv in rows:
        on_order = counted_on_order(orders.get(inv.product_id, []), inv.stock_as_of, today)
        if inv.unit_cost is None:
            without_cost += 1 if (inv.current_stock or on_order) else 0
            continue
        stock_value += (inv.current_stock or 0) * float(inv.unit_cost)
        on_order_value += on_order * float(inv.unit_cost)
    return {"stock_value": round(stock_value, 2), "on_order_value": round(on_order_value, 2), "stock_without_cost": without_cost}


async def org_currency(db: AsyncSession, organization_id: uuid.UUID) -> str:
    org = await db.get(Organization, organization_id)
    return org.currency if org is not None and org.currency else HOME.currency


async def buy_list_for_client(db: AsyncSession, include_all: bool) -> list[dict]:
    today = today_utc()
    products = {p.id: p for p in (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()}
    inventories = {i.product_id: i for i in (await db.execute(select(ProductInventory))).scalars().all()}
    recs: dict[uuid.UUID, list[PurchaseRecommendation]] = {}
    for r in (await db.execute(select(PurchaseRecommendation))).scalars().all():
        recs.setdefault(r.product_id, []).append(r)
    overrides: dict[uuid.UUID, PurchaseOverride] = {}
    for o in (await db.execute(select(PurchaseOverride).order_by(PurchaseOverride.created_at))).scalars().all():
        overrides[o.product_id] = o  # the latest per product wins
    trend_names = {t.id: t.name for t in (await db.execute(select(Trend).where(Trend.id.in_({r.trend_id for rs in recs.values() for r in rs if r.trend_id})))).scalars().all()} if recs else {}

    items = []
    for product_id, product_recs in recs.items():
        product, inv = products.get(product_id), inventories.get(product_id)
        best = _best_recommendation(product_recs)
        if product is None or inv is None or best is None:
            continue
        override = standing_override(overrides.get(product_id), best, inv)
        order_qty = override.override_qty if override else best.recommended_qty
        if not include_all and best.recommended_qty == 0 and not (override and override.override_qty > 0):
            continue
        rate = float(best.weekly_rate) if best.weekly_rate is not None else float(inv.avg_weekly_sell_through or 0)
        multiplier = float(best.demand_uplift_multiplier)
        adjusted = rate * multiplier
        # The stock position: on hand plus units already ordered and on the way (app/purchase_orders.py).
        position = inv.current_stock + best.on_order if inv.current_stock is not None else None
        weeks_of_cover = round(position / adjusted, 1) if adjusted > 0 and position is not None else None
        cost = float(inv.unit_cost) if inv.unit_cost is not None else None  # what a unit costs the client (0088); None = not known
        order_by = days_until = None
        if weeks_of_cover is not None and inv.lead_time_days is not None:
            runs_out = today + timedelta(days=round(weeks_of_cover * 7))
            order_by = runs_out - timedelta(days=inv.lead_time_days)
            days_until = (order_by - today).days
        trend_name = trend_names.get(best.trend_id) if best.trend_id else None
        if best.trend_driven and trend_name:
            why = f"Rising interest in “{trend_name}”: about {round((multiplier - 1) * 100)}% above your normal rate."
        elif best.trend_driven:
            why = f"Search interest is rising: about {round((multiplier - 1) * 100)}% above your normal rate."
        else:
            why = "Routine reorder at your normal rate."
        items.append({
            "product_id": str(product_id), "product_name": product.name, "sku": product.sku,
            "on_hand": inv.current_stock, "on_order": best.on_order,
            # When the stock count was taken: every quantity here rests on it (app/stock.py).
            "stock_as_of": inv.stock_as_of.isoformat() if inv.stock_as_of else None, "stock_source": inv.stock_source,
            "stock_age_days": (age := stock_age_days(inv.stock_as_of, today)),
            "stock_stale": inv.current_stock is not None and (age is None or age > STALE_AFTER_DAYS), "weekly_rate": round(rate, 1), "rate_source": best.rate_source,
            "trend_multiplier": round(multiplier, 2), "adjusted_weekly": round(adjusted, 1), "weeks_of_cover": weeks_of_cover,
            "unit_cost": cost, "order_value": _value(order_qty, cost), "stock_value": _value(inv.current_stock, cost),
            "on_order_value": _value(best.on_order, cost),
            "risk_level": best.risk_level, "lead_time_days": inv.lead_time_days, "supplier": inv.supplier, "moq": inv.moq, "recommended_qty": best.recommended_qty,
            "order_qty": order_qty, "order_by": order_by.isoformat() if order_by else None, "days_until_order": days_until,
            "urgency": _urgency(days_until) if order_qty > 0 else "none", "why": why, "trend_name": trend_name, "trend_driven": best.trend_driven,
            "override": None if override is None else {
                "qty": override.override_qty, "was": override.recommended_qty, "reason": override.reason,
                "at": override.created_at.isoformat() if override.created_at else None,
            },
        })
    items.sort(key=lambda i: (URGENCY_ORDER[i["urgency"]], RISK_ORDER.get(i["risk_level"], 3), i["product_name"].lower()))
    return items


class BuyListResponse(BaseModel):
    generated_on: date
    items: list[dict]
    counts: dict
    currency: str = "USD"  # the organization's: every value here is in it
    # order_value / orders_without_cost (the orders listed), stock_value / on_order_value / stock_without_cost (all stock)
    values: dict = {}


@router.get("/buy-list", response_model=BuyListResponse)
async def get_buy_list(
    include_all: bool = Query(False, description="Also list products that need no order"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BuyListResponse:
    items = await buy_list_for_client(db, include_all)
    counts = {u: sum(1 for i in items if i["urgency"] == u) for u in ("now", "this_week", "this_month", "later")}
    today = today_utc()
    return BuyListResponse(
        generated_on=today, items=items, counts={**counts, "total": len(items)},
        currency=await org_currency(db, current_user.organization_id), values={**order_totals(items), **await stock_worth(db, today)},
    )


class BudgetPlanResponse(BaseModel):
    generated_on: date
    currency: str  # the organization's: the amount and every value here are in it
    bought: list[dict]  # Buy List lines with budget_qty, budget_value, cut
    deferred: list[dict]  # did not fit
    unpriced: list[dict]  # no unit cost: cannot be planned
    totals: dict  # budget, spent, left, deferred_value


@router.get("/buy-list/budget", response_model=BudgetPlanResponse)
async def get_budget_plan(
    amount: float = Query(gt=0, le=1_000_000_000_000, description="What there is to spend, in the organization's currency"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BudgetPlanResponse:
    plan = fit_to_budget(await buy_list_for_client(db, False), amount)
    return BudgetPlanResponse(generated_on=today_utc(), currency=await org_currency(db, current_user.organization_id), **plan)


_cell = cell  # app/csv_safe.py: the same protection for every export


def _file_part(supplier: str | None) -> str:
    """The supplier in the download's file name: letters and digits only, so it can never break the header."""
    if supplier is None:
        return ""
    return (re.sub(r"[^A-Za-z0-9]+", "-", supplier).strip("-")[:40] or "no-supplier") + "-"


def same_supplier(item: dict, supplier: str) -> bool:
    """`supplier` as asked for (case ignored); an empty one means the orders with no supplier set."""
    return (item.get("supplier") or "").casefold() == supplier.strip().casefold()


@router.get("/buy-list/export.csv")
async def export_buy_list(
    supplier: str | None = Query(None, description="Only this supplier's orders; empty = the orders with no supplier set"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    items = [i for i in await buy_list_for_client(db, False) if i["order_qty"] > 0 and (supplier is None or same_supplier(i, supplier))]
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["Supplier", "SKU", "Product", "Order quantity", "Recommended quantity", "Order by", "Urgency", "On hand", "On order", "Stock counted on", "Weekly sales rate",
                     "Rate from", "Trend uplift", "Weeks of cover", "Lead time (days)", "Risk", "Why", "Changed because", "Unit cost", "Order value"])
    for i in items:
        writer.writerow([_cell(c) for c in [
            i["supplier"] or "", i["sku"], i["product_name"], i["order_qty"], i["recommended_qty"], i["order_by"], i["urgency"].replace("_", " "),
            i["on_hand"], i["on_order"], i["stock_as_of"][:10] if i["stock_as_of"] else "", i["weekly_rate"], "your sales" if i["rate_source"] == "sales" else "entered rate", i["trend_multiplier"],
            i["weeks_of_cover"], i["lead_time_days"], i["risk_level"].lower(), i["why"], i["override"]["reason"] if i["override"] else "",
            "" if i["unit_cost"] is None else f"{i['unit_cost']:.2f}", "" if i["order_value"] is None else f"{i['order_value']:.2f}",
        ]])
    return Response(
        content="﻿" + out.getvalue(),  # the BOM makes Excel read accents correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="buy-list-{_file_part(supplier)}{today_utc().isoformat()}.csv"'},
    )


@router.post("/buy-list/{product_id}/override", status_code=status.HTTP_201_CREATED)
async def set_override(
    product_id: uuid.UUID,
    payload: OverrideIn,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    await _product(db, product_id)
    inv = await db.get(ProductInventory, product_id)
    recs = (await db.execute(select(PurchaseRecommendation).where(PurchaseRecommendation.product_id == product_id))).scalars().all()
    best = _best_recommendation(list(recs))
    if inv is None or best is None or inv.current_stock is None or inv.lead_time_days is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no recommendation for this product yet, so there is nothing to change.")
    window_weeks = await _active_window_weeks(db)
    row = PurchaseOverride(
        organization_id=current_user.organization_id, product_id=product_id, recommended_qty=best.recommended_qty,
        override_qty=payload.qty, reason=payload.reason.strip(), stock_at_decision=inv.current_stock, on_order=best.on_order,
        safety_stock_units=best.safety_stock_units, horizon_days=inv.lead_time_days + window_weeks * 7, decided_by=current_user.user_id,
    )
    db.add(row)
    await db.flush()
    out = {"id": str(row.id), "product_id": str(product_id), "recommended_qty": row.recommended_qty, "override_qty": row.override_qty, "reason": row.reason}
    await db.commit()
    return out


class OverridesResponse(BaseModel):
    summary: dict
    items: list[dict]


@router.get("/buy-list/overrides", response_model=OverridesResponse)
async def get_overrides(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OverridesResponse:
    """Each quantity change and, once the days it had to cover have passed, whether it beat the recommendation: what
    was actually needed over that time (what sold, plus safety stock, less the stock on hand then) against both numbers."""
    today = today_utc()
    overrides = (await db.execute(select(PurchaseOverride).order_by(PurchaseOverride.created_at.desc()).limit(200))).scalars().all()
    names = {p.id: p.name for p in (await db.execute(select(Product))).scalars().all()}
    rows, _ = await load_inputs(db, list({o.product_id for o in overrides})) if overrides else ({}, {})
    items, evaluated, better, worse = [], 0, 0, 0
    for o in overrides:
        decided = o.created_at.astimezone(timezone.utc).date() if o.created_at else today
        end = decided + timedelta(days=o.horizon_days)
        entry = {
            "id": str(o.id), "product_id": str(o.product_id), "product_name": names.get(o.product_id, "(removed)"),
            "recommended_qty": o.recommended_qty, "override_qty": o.override_qty, "reason": o.reason, "decided_on": decided.isoformat(),
            "evaluated_on": end.isoformat(), "status": "pending", "needed": None, "winner": None,
        }
        if end <= today:  # the covered days [decided, end) are all over
            sold = sum(r["units_sold"] - r["returned_units"] for r in rows.get(o.product_id, []) if decided <= r["sale_date"] < end)
            needed = needed_units(sold, o.safety_stock_units, o.stock_at_decision, o.on_order)
            e_rec, e_over = abs(o.recommended_qty - needed), abs(o.override_qty - needed)
            winner = "override" if e_over < e_rec else "recommendation" if e_rec < e_over else "same"
            entry.update(status="evaluated", needed=needed, winner=winner)
            evaluated += 1
            better += winner == "override"
            worse += winner == "recommendation"
        items.append(entry)
    summary = {
        "total": len(items), "evaluated": evaluated, "override_closer": better, "recommendation_closer": worse,
        "same": evaluated - better - worse, "pending": len(items) - evaluated,
    }
    return OverridesResponse(summary=summary, items=items)


__all__ = ["router"]
