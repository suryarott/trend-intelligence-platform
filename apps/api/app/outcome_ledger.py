"""The outcome ledger's database side (the scoring maths is in app/outcomes.py): saving each Monday's restock
recommendations, and scoring forecasts and recommendations once what they were about has happened.

Rows are written once and never revised. A forecast week is scored when the week is over, a recommendation when the
days its order had to cover are over, and only when the client's sales data reaches that far, so a week the file never
covered is not scored as "nothing sold".

All reads and writes are tenant-scoped by row-level security: the caller's session already has its organization set."""

from __future__ import annotations

import uuid
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.demand_forecast import STOCKOUT_CENSOR_DAYS
from app.models import (
    ForecastWeekOutcome,
    ProductForecast,
    ProductInventory,
    ProductStockout,
    PurchaseRecommendation,
    PurchaseRecommendationOutcome,
    PurchaseRecommendationSnapshot,
    ScoringRule,
    SalesHistory,
)
from app.outcomes import SETTLE_DAYS, needed_units, recommendation_verdict, score_forecast_week
from app.product_forecasts import load_inputs, sales_coverage

DEFAULT_WINDOW_WEEKS = 8


async def scored_rows(db, forecasts_since: date, recommendations_since: date) -> tuple[list[dict], list[dict]]:
    """(scored forecast weeks, scored recommendations) in the shapes app/outcomes.py pools. Whose rows they are is the session's
    business: a client's session sees its own (row-level security), the admin session sees every client's."""
    o = ForecastWeekOutcome
    forecast_rows = [
        {"product_id": r[0], "week_start": r[1], "weeks_ahead": r[2], "method": r[3], "forecast": float(r[4]), "actual": float(r[5]),
         "abs_error": float(r[6]), "naive_abs_error": None if r[7] is None else float(r[7]), "in_range": r[8]}
        for r in (await db.execute(
            select(o.product_id, o.week_start, o.weeks_ahead, o.method, o.forecast, o.actual, o.abs_error, o.naive_abs_error, o.in_range)
            .where(o.week_start >= forecasts_since)
        )).all()
    ]
    # A week the product was out of stock most of says nothing about the forecast: what sold was what was there. Read from
    # the stockouts as they are now, so a stockout the client enters after the week was scored still takes it out.
    stockouts = await _stockouts_by_product(db, {r["product_id"] for r in forecast_rows if r["product_id"] is not None})
    forecast_rows = [r for r in forecast_rows if not out_of_stock_week(stockouts.get(r["product_id"], []), r["week_start"])]
    ro, rs = PurchaseRecommendationOutcome, PurchaseRecommendationSnapshot
    rec_rows = [
        {"verdict": r[0], "recommended_qty": r[1], "needed_units": r[2], "rate_source": r[3], "trend_driven": r[4], "window_start": r[5],
         "organization_id": r[6], "product_id": r[7], "window_end": r[8], "stock_as_of": r[9], "units_sold": r[10],
         "weekly_rate": None if r[11] is None else float(r[11]), "multiplier": float(r[12])}
        for r in (await db.execute(
            select(ro.verdict, ro.recommended_qty, ro.needed_units, rs.rate_source, rs.trend_driven, ro.window_start, ro.organization_id,
                   ro.product_id, ro.window_end, rs.stock_as_of, ro.units_sold, rs.weekly_rate, rs.demand_uplift_multiplier)
            .join(rs, rs.id == ro.snapshot_id).where(ro.window_start >= recommendations_since)
        )).all()
    ]
    return forecast_rows, rec_rows


async def _stockouts_by_product(db, product_ids: set) -> dict:
    if not product_ids:
        return {}
    out: dict = {}
    for product_id, start, end in (await db.execute(
        select(ProductStockout.product_id, ProductStockout.start_date, ProductStockout.end_date).where(ProductStockout.product_id.in_(product_ids))
    )).all():
        out.setdefault(product_id, []).append((start, end))
    return out


def out_of_stock_week(periods: list[tuple[date, date | None]], week_start: date) -> bool:
    """True when the product was out of stock on STOCKOUT_CENSOR_DAYS or more of the week (the forecast's own rule for a week
    that tells nothing about demand, app/demand_forecast.py)."""
    days = sum(1 for i in range(7) if any(s <= week_start + timedelta(days=i) <= (e or date.max) for s, e in periods))
    return days >= STOCKOUT_CENSOR_DAYS


def best_recommendation(rows: list[PurchaseRecommendation]) -> PurchaseRecommendation | None:
    """The row that asks for the most (a trend-driven one over a routine one on a tie)."""
    return max(rows, key=lambda r: (r.recommended_qty, r.trend_driven), default=None) if rows else None


async def active_window_weeks(db) -> tuple[str | None, int]:
    """(active scoring rule version, the weeks of cover an order is planned for)."""
    rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
    if rule is None:
        return None, DEFAULT_WINDOW_WEEKS
    return rule.version, int(rule.params_json["purchase_recommendation"]["trend_window_weeks"])


async def save_recommendation_snapshots(db, organization_id: uuid.UUID, snapshot_date: date, forecasts: dict | None = None) -> int:
    """Keeps this Monday's recommendation for each product that has one (the biggest ask, as the buy list shows it),
    with the stock, lead time, rate and rule version it was based on. The first run of a day stands."""
    version, window_weeks = await active_window_weeks(db)
    by_product: dict[uuid.UUID, list[PurchaseRecommendation]] = {}
    for rec in (await db.execute(select(PurchaseRecommendation))).scalars().all():
        by_product.setdefault(rec.product_id, []).append(rec)
    inventories = {i.product_id: i for i in (await db.execute(select(ProductInventory))).scalars().all()}
    saved = 0
    for product_id, recs in by_product.items():
        best, inv = best_recommendation(recs), inventories.get(product_id)
        if best is None or inv is None or inv.current_stock is None:
            continue
        forecast = (forecasts or {}).get(product_id) or {}
        values = dict(
            organization_id=organization_id, product_id=product_id, snapshot_date=snapshot_date, trend_id=best.trend_id,
            recommended_qty=best.recommended_qty, risk_level=best.risk_level, trend_driven=best.trend_driven,
            demand_uplift_multiplier=best.demand_uplift_multiplier, weekly_rate=best.weekly_rate, rate_source=best.rate_source,
            stock_at_decision=inv.current_stock, stock_as_of=inv.stock_as_of, on_order=best.on_order, safety_stock_units=best.safety_stock_units, lead_time_days=inv.lead_time_days,
            moq=max(1, inv.moq or 1), horizon_days=(inv.lead_time_days or 0) + window_weeks * 7,
            scoring_rules_version=best.scoring_rules_version or version or "unknown",
            forecast_method=forecast.get("method") if forecast.get("state") == "ready" else None,
            engine_version=forecast.get("engine_version"),
        )
        result = await db.execute(
            pg_insert(PurchaseRecommendationSnapshot).values(**values).on_conflict_do_nothing(constraint="uq_rec_snapshots_product_date")
        )
        saved += result.rowcount or 0
    return saved


def _net_units(rows: list[dict], start: date, end_exclusive: date) -> int:
    units = sum(r["units_sold"] - r["returned_units"] for r in rows if start <= r["sale_date"] < end_exclusive)
    return max(0, units)


def _stockout_days(periods: list[tuple[date, date | None]], start: date, end_exclusive: date, today: date) -> int:
    days = 0
    day = start
    while day < end_exclusive:
        if any(s <= day <= (e or today) for s, e in periods):
            days += 1
        day += timedelta(days=1)
    return days


async def score_due_outcomes(db, organization_id: uuid.UUID, today: date) -> dict:
    """Scores every forecast week and recommendation that is due and not yet scored. Safe to run any time and to repeat."""
    coverage = await sales_coverage(db, today)
    if coverage is None:
        return {"forecast_weeks_scored": 0, "recommendations_scored": 0, "sales_through": None}
    return {
        "forecast_weeks_scored": await _score_forecast_weeks(db, organization_id, today, coverage),
        "recommendations_scored": await _score_recommendations(db, organization_id, today, coverage),
        "sales_through": coverage.isoformat(),
    }


async def _score_forecast_weeks(db, organization_id: uuid.UUID, today: date, coverage: date) -> int:
    due = (
        await db.execute(
            select(ProductForecast)
            .outerjoin(
                ForecastWeekOutcome,
                (ForecastWeekOutcome.product_id == ProductForecast.product_id)
                & (ForecastWeekOutcome.made_on == ProductForecast.made_on)
                & (ForecastWeekOutcome.week_start == ProductForecast.week_start),
            )
            .where(
                ForecastWeekOutcome.id.is_(None),
                ProductForecast.product_id.is_not(None),  # a deleted product's forecasts have no sales to be scored against
                ProductForecast.week_start + 6 + SETTLE_DAYS < today,  # the week is over and its sales have settled
                ProductForecast.week_start + 6 <= coverage,  # and the client's sales data reaches the end of it
            )
        )
    ).scalars().all()
    if not due:
        return 0
    rows, _ = await load_inputs(db, list({f.product_id for f in due}))
    written = 0
    for f in due:
        actual = _net_units(rows.get(f.product_id, []), f.week_start, f.week_start + timedelta(days=7))
        naive = None if f.naive_units is None else float(f.naive_units)
        scored = score_forecast_week(float(f.units), float(f.low), float(f.high), naive, actual)
        result = await db.execute(
            pg_insert(ForecastWeekOutcome).values(
                organization_id=organization_id, product_id=f.product_id, made_on=f.made_on, week_start=f.week_start,
                weeks_ahead=f.step if f.step is not None else max(1, (f.week_start - f.made_on).days // 7 + 1),
                method=f.method, basis=f.basis, engine_version=f.engine_version, forecast=f.units, low=f.low, high=f.high,
                naive=naive, actual=actual, scored_on=today, **scored,
            ).on_conflict_do_nothing(constraint="uq_forecast_week_outcomes")
        )
        written += result.rowcount or 0
    return written


async def _score_recommendations(db, organization_id: uuid.UUID, today: date, coverage: date) -> int:
    due = (
        await db.execute(
            select(PurchaseRecommendationSnapshot)
            .outerjoin(PurchaseRecommendationOutcome, PurchaseRecommendationOutcome.snapshot_id == PurchaseRecommendationSnapshot.id)
            .where(
                PurchaseRecommendationOutcome.id.is_(None),
                PurchaseRecommendationSnapshot.product_id.is_not(None),
                PurchaseRecommendationSnapshot.snapshot_date + PurchaseRecommendationSnapshot.horizon_days + SETTLE_DAYS <= today,
                PurchaseRecommendationSnapshot.snapshot_date + PurchaseRecommendationSnapshot.horizon_days - 1 <= coverage,
            )
        )
    ).scalars().all()
    if not due:
        return 0
    rows, stockouts = await load_inputs(db, list({s.product_id for s in due}))
    written = 0
    for s in due:
        start, end = s.snapshot_date, s.snapshot_date + timedelta(days=s.horizon_days)
        sold = _net_units(rows.get(s.product_id, []), start, end)
        out_days = _stockout_days(stockouts.get(s.product_id, []), start, end, today)
        needed = needed_units(sold, s.safety_stock_units, s.stock_at_decision, s.on_order)
        result = await db.execute(
            pg_insert(PurchaseRecommendationOutcome).values(
                organization_id=organization_id, product_id=s.product_id, snapshot_id=s.id, window_start=start, window_end=end,
                units_sold=sold, needed_units=needed, recommended_qty=s.recommended_qty, stockout_days=out_days,
                verdict=recommendation_verdict(s.recommended_qty, needed, s.moq, out_days), scored_on=today,
            ).on_conflict_do_nothing(constraint="uq_rec_outcomes_snapshot")
        )
        written += result.rowcount or 0
    return written
