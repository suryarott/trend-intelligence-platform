"""Loading a product's sales and stockouts, forecasting from them (app/demand_forecast.py), and saving the weekly
forecast so a week can later be compared with what actually sold.

All reads are tenant-scoped by row-level security: the caller's session already has its organization set."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.demand_forecast import HORIZON, MIN_WEEKS, build_forecast, build_weeks
from app.market_trend import search_keyword
from app.models import KeywordMarketTrend, ProductForecast, ProductStockout, SalesHistory


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


# A source (CSV upload, Shopify) whose newest row is older than this has stopped being used and no longer holds coverage back.
ACTIVE_SOURCE_DAYS = 42


async def sales_coverage(db, today: date | None = None) -> date | None:
    """The last day this organization's sales data is complete for: the earliest "newest day" among its sources still in
    use. With a CSV uploaded through Sunday and Shopify synced through today, a week is only complete once the CSV reaches
    it too; one source's newest day alone would score the other's missing days as nothing sold. A source silent for
    ACTIVE_SOURCE_DAYS has stopped (a client who moved from CSV to Shopify) and is ignored."""
    today = today or today_utc()
    newest = [d for (d,) in (await db.execute(select(func.max(SalesHistory.sale_date)).group_by(SalesHistory.source))).all() if d is not None]
    active = [d for d in newest if (today - d).days <= ACTIVE_SOURCE_DAYS]
    return min(active) if active else (max(newest) if newest else None)


async def load_inputs(db, product_ids: list[uuid.UUID] | None = None) -> tuple[dict, dict]:
    """({product_id: daily rows}, {product_id: [(start, end)]}) for this organization's products. A day's sales are
    summed across channels: the forecast is for the product, not for a shop."""
    sales_query = select(
        SalesHistory.product_id, SalesHistory.sale_date, func.sum(SalesHistory.units_sold),
        func.sum(func.coalesce(SalesHistory.returned_units, 0)), func.max(SalesHistory.promo),
    ).where(SalesHistory.product_id.is_not(None)).group_by(SalesHistory.product_id, SalesHistory.sale_date)
    stock_query = select(ProductStockout.product_id, ProductStockout.start_date, ProductStockout.end_date)
    if product_ids is not None:
        sales_query = sales_query.where(SalesHistory.product_id.in_(product_ids))
        stock_query = stock_query.where(ProductStockout.product_id.in_(product_ids))
    rows: dict = defaultdict(list)
    for product_id, day, units, returned, promo in (await db.execute(sales_query)).all():
        rows[product_id].append({"sale_date": day, "units_sold": int(units or 0), "returned_units": int(returned or 0), "promo": promo})
    stockouts: dict = defaultdict(list)
    for product_id, start, end in (await db.execute(stock_query)).all():
        stockouts[product_id].append((start, end))
    return rows, stockouts


def forecast_product(rows: dict, stockouts: dict, product_id: uuid.UUID, today: date | None = None, horizon: int = HORIZON,
                     search: dict | None = None) -> dict:
    """`search`: {product_id: weekly Google interest by Monday} (load_search_series), optional."""
    return build_forecast(rows.get(product_id, []), stockouts.get(product_id, []), today or today_utc(), horizon, (search or {}).get(product_id))


async def load_search_series(db, products) -> dict:
    """{product_id: {Monday: Google interest}} from the stored weekly market-trend series (five years, app/market_trend.py) of
    each product's search phrase, for the search-seasons method. Products without a stored series are left out."""
    keywords = {p.id: k for p in products if (k := search_keyword(p))}
    if not keywords:
        return {}
    series = {
        r.keyword: r.series
        for r in (await db.execute(select(KeywordMarketTrend).where(KeywordMarketTrend.keyword.in_(set(keywords.values())), KeywordMarketTrend.series.is_not(None)))).scalars().all()
    }
    out = {}
    for pid, keyword in keywords.items():
        points = series.get(keyword) or []
        by_week = {}
        for day, value in points:
            d = date.fromisoformat(str(day)[:10])
            by_week[d - timedelta(days=d.weekday())] = float(value)
        if by_week:
            out[pid] = by_week
    return out


async def save_weekly_forecast(db, organization_id: uuid.UUID, product_id: uuid.UUID, result: dict, made_on: date) -> int:
    """Upserts the 12 forecast weeks of a ready forecast under `made_on` (re-running the same Monday replaces them)."""
    if result.get("state") != "ready":
        return 0
    for step, point in enumerate(result["forecast"], start=1):
        values = dict(
            organization_id=organization_id, product_id=product_id, made_on=made_on,
            week_start=date.fromisoformat(point["week_start"]), units=point["units"], low=point["low"], high=point["high"],
            method=result["method"], naive_units=result.get("naive_weekly"), engine_version=result.get("engine_version"),
            basis=result.get("basis", "own"), step=step,
        )
        await db.execute(
            pg_insert(ProductForecast).values(**values).on_conflict_do_update(
                constraint="uq_product_forecasts_made_week",
                set_={k: values[k] for k in ("units", "low", "high", "method", "naive_units", "engine_version", "basis", "step")},
            )
        )
    return len(result["forecast"])


async def reconcile(db, product_ids: list[uuid.UUID] | None = None, today: date | None = None, weeks: int = 12) -> list[dict]:
    """Forecast vs what actually sold, week by week, for the weeks that are over. Each week is compared with the latest
    forecast made at least a week before it started (a forecast made on the day cannot be wrong)."""
    today = today or today_utc()
    last_done = _monday(today) - timedelta(weeks=1)
    first = last_done - timedelta(weeks=weeks - 1)
    coverage = await sales_coverage(db, today)
    if coverage is None:
        return []
    # Only weeks the sales data covers to their Sunday: a week the file never reached is not "nothing sold".
    last_done = min(last_done, _monday(coverage + timedelta(days=1)) - timedelta(weeks=1))
    query = select(ProductForecast).where(
        ProductForecast.week_start >= first, ProductForecast.week_start <= last_done, ProductForecast.product_id.is_not(None),
    )
    if product_ids is not None:
        query = query.where(ProductForecast.product_id.in_(product_ids))
    snapshots = (await db.execute(query)).scalars().all()
    chosen: dict[tuple, ProductForecast] = {}
    for s in snapshots:
        if s.made_on > s.week_start - timedelta(days=7):
            continue
        key = (s.product_id, s.week_start)
        if key not in chosen or s.made_on > chosen[key].made_on:
            chosen[key] = s
    if not chosen:
        return []
    rows, _ = await load_inputs(db, list({k[0] for k in chosen}))
    out = []
    for (product_id, week_start), snap in sorted(chosen.items(), key=lambda kv: (kv[0][1], str(kv[0][0]))):
        actual = _net_units(rows.get(product_id, []), week_start)
        out.append({
            "product_id": product_id, "week_start": week_start, "forecast": float(snap.units), "low": float(snap.low),
            "high": float(snap.high), "actual": actual, "method": snap.method, "made_on": snap.made_on,
        })
    return out


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _net_units(rows: list[dict], week_start: date) -> int:
    end = week_start + timedelta(days=6)
    units = returned = 0
    for r in rows:
        if week_start <= r["sale_date"] <= end:
            units += r["units_sold"]
            returned += r["returned_units"]
    return max(0, units - returned)


__all__ = ["MIN_WEEKS", "build_weeks", "forecast_product", "load_inputs", "reconcile", "sales_coverage", "save_weekly_forecast", "today_utc"]
