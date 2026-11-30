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
from app.launch_forecast import MAX_ANALOGS, build_launch_forecast, known_launch, launch_curve
from app.lookalikes import pick_lookalikes
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import KeywordMarketTrend, Product, ProductForecast, ProductStockout, SalesHistory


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
            basis=result.get("basis", "own"),
            # A launch forecast's weeks start at the launch, not after the last week of data: its distance ahead is left to
            # the dates (app/outcome_ledger.py reads a missing step as weeks from made_on).
            step=None if result.get("basis") == "launch" else step,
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


def lookalike_meta(product: Product) -> dict:
    """What app/lookalikes.py compares a product on."""
    return {"category": product.category, "embedding": None if product.description_embedding is None else list(product.description_embedding),
            "price": None if product.price is None else float(product.price)}


async def sales_data_begins(db) -> date | None:
    """The first day of this organization's sales data: a product first selling well after it launched within the data."""
    return await db.scalar(select(func.min(SalesHistory.sale_date)))


async def launch_lookalikes(db, product: Product, today: date) -> list[dict]:
    """The client's products most like this one whose launch is known and that have sold for MIN_CURVE_WEEKS since, best
    first, each with its weekly sales since launch (`curve`): the inputs of app/launch_forecast.py."""
    others = (await db.execute(select(Product).where(Product.status != WATCH_STATUS, Product.id != product.id))).scalars().all()
    picked = pick_lookalikes(lookalike_meta(product), {p.id: lookalike_meta(p) for p in others}, limit=MAX_ANALOGS * 2)
    if not picked:
        return []
    by_id = {p.id: p for p in others}
    rows, stockouts = await load_inputs(db, [pid for pid, _ in picked])
    begins = await sales_data_begins(db)
    out = []
    for pid, similarity in picked:
        first_sale = min((r["sale_date"] for r in rows.get(pid, []) if r["units_sold"] > 0), default=None)
        launch, source = known_launch(by_id[pid].launch_date, first_sale, begins)
        curve = launch_curve(rows.get(pid, []), stockouts.get(pid, []), launch, today) if launch else None
        if curve:
            out.append({"product_id": str(pid), "name": by_id[pid].name, "similarity": similarity, "launch_date": launch.isoformat(),
                        "launch_source": source, "curve": curve})
    return out[:MAX_ANALOGS]


async def launch_forecast(db, product: Product, today: date) -> dict | None:
    """The look-alike launch forecast for a product with a launch date, or None (no date, or too few look-alikes)."""
    if product.launch_date is None:
        return None
    return build_launch_forecast(product.launch_date, await launch_lookalikes(db, product, today), today)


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


__all__ = ["MIN_WEEKS", "build_weeks", "forecast_product", "launch_forecast", "load_inputs", "reconcile", "sales_coverage", "save_weekly_forecast", "today_utc"]
