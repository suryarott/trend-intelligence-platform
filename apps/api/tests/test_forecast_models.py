"""Forecast engine df-2 (2026-10-25), from the 2026-10-23 review: a slow-seller method (Teunter-Syntetos-Babai) for products
that sell nothing in many weeks, and a search-seasons method that shapes a short sales history by how Google searches moved over
the same weeks last year. Both compete in the same backtest as the others and are used only when they beat the plain average."""

import json
import math
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.demand_forecast import (
    ENGINE_VERSION, SEASONAL_MIN_WEEKS, Week, _fit_search_season, _fit_tsb, _fitters_for, build_forecast, search_covers,
)
from app.product_forecasts import load_search_series
from app.routers import forecasting as api

TODAY = date(2026, 10, 25)
MONDAY = TODAY - timedelta(days=TODAY.weekday())


def _season(week_index: int) -> float:
    """A yearly shape: 1.0 on average, 1.8 at the peak, 0.2 in the trough."""
    return 1.0 + 0.8 * math.sin(2 * math.pi * week_index / 52)


def _rows(weekly: list[float], end_monday: date) -> list[dict]:
    start = end_monday - timedelta(weeks=len(weekly))
    rows = []
    for w, units in enumerate(weekly):
        for d in range(7):
            rows.append({"sale_date": start + timedelta(weeks=w, days=d), "units_sold": int(units) // 7 + (1 if d < int(units) % 7 else 0), "returned_units": 0, "promo": None})
    return rows


def _search(first_monday: date, weeks: int, index_of_first: int) -> dict:
    return {first_monday + timedelta(weeks=i): 50 * _season(index_of_first + i) for i in range(weeks)}


# --- the methods ----------------------------------------------------------------------------------------------


def test_the_slow_seller_method_smooths_how_often_and_how_many_apart():
    y = [0, 0, 6, 0, 0, 6] * 6  # sells 6 every third week: 2 a week on average
    assert _fit_tsb(y)(3) == [pytest.approx(2.0, abs=0.6)] * 3
    assert _fit_tsb([0.0] * 12)(2) == [0.0, 0.0]


def test_search_seasons_shape_the_recent_level_by_last_years_searches():
    starts = [MONDAY - timedelta(weeks=12 - i) for i in range(12)]
    year = timedelta(weeks=52)
    search = {s - year: 10.0 for s in starts}  # flat a year before the recent weeks...
    search[starts[-1] + timedelta(weeks=1) - year] = 15.0  # ...then up 50% the week after
    search[starts[-1] + timedelta(weeks=2) - year] = 40.0  # ...then 4x, held to the 2x cap
    forecast = _fit_search_season([20.0] * 12, starts, search)(3)
    assert forecast == [pytest.approx(30.0), pytest.approx(40.0), pytest.approx(20.0)]  # week 3 has no reading: the level


def test_each_product_is_offered_the_methods_that_fit_it():
    weeks = [Week(MONDAY - timedelta(weeks=30 - i), 0) for i in range(30)]
    steady, slow = [10.0] * 30, [0.0, 0.0, 9.0] * 10
    assert "tsb" not in _fitters_for(weeks, steady, None) and "tsb" in _fitters_for(weeks, slow, None)
    covering = {w.start - timedelta(weeks=52): 1.0 for w in weeks}
    assert "search_season" in _fitters_for(weeks, steady, covering)
    assert "search_season" not in _fitters_for(weeks, steady, {})  # no search series
    assert not search_covers([w.start for w in weeks], dict(list(covering.items())[:20]))  # 20 of 30 weeks covered: too thin
    long_weeks = [Week(MONDAY - timedelta(weeks=SEASONAL_MIN_WEEKS - i), 0) for i in range(SEASONAL_MIN_WEEKS)]
    long_cover = {w.start - timedelta(weeks=52): 1.0 for w in long_weeks}
    assert "search_season" not in _fitters_for(long_weeks, [10.0] * SEASONAL_MIN_WEEKS, long_cover)  # its own "last year" applies


def test_a_seasonal_product_with_one_year_of_sales_is_forecast_by_its_searches():
    n = 60  # just over a year: too short for "last year"
    weekly = [round(40 * _season(i)) for i in range(n)]
    first = MONDAY - timedelta(weeks=n)
    search = _search(first - timedelta(weeks=52), n + 52 + 12, -52)  # the search series runs the same shape a year earlier
    with_search = build_forecast(_rows(weekly, MONDAY), [], TODAY, search=search)
    without = build_forecast(_rows(weekly, MONDAY), [], TODAY)
    assert with_search["engine_version"] == ENGINE_VERSION == "df-2"
    assert with_search["method"] == "search seasons"
    assert with_search["accuracy"]["wmape"] < without["accuracy"]["wmape"]
    # the coming weeks follow last year's searches up the curve instead of staying flat
    expected = [40 * _season(n + i) for i in range(4)]
    assert [p["units"] for p in with_search["forecast"][:4]] == [pytest.approx(e, rel=0.35) for e in expected]


def test_a_steady_product_keeps_its_simple_method_even_with_a_search_series():
    weekly = [40] * 30
    first = MONDAY - timedelta(weeks=30)
    flat_search = {first - timedelta(weeks=52) + timedelta(weeks=i): 50.0 for i in range(30 + 52 + 12)}
    assert build_forecast(_rows(weekly, MONDAY), [], TODAY, search=flat_search)["method"] == "recent average"


# --- against the database -------------------------------------------------------------------------------------


async def test_the_search_series_is_read_by_week_and_the_product_forecast_uses_it(admin_conn, make_org):
    org = await make_org()
    keyword = f"seasonal widget {uuid.uuid4().hex[:6]}"
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Widget', 'manual', 'active', $2::jsonb) RETURNING id",
        org, json.dumps({"search_query": [keyword]}))
    today = datetime.now(timezone.utc).date()
    this_monday = today - timedelta(days=today.weekday())
    n = 60
    first = this_monday - timedelta(weeks=n)
    for row in _rows([round(40 * _season(i)) for i in range(n)], this_monday):
        await admin_conn.execute(
            "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
            org, pid, row["sale_date"], row["units_sold"], f"{pid}:{row['sale_date']}")
    # Google's weekly points are dated Sundays: they must land on the Monday of their week
    series = [[(first - timedelta(weeks=52) + timedelta(weeks=i) - timedelta(days=1)).isoformat(), round(50 * _season(i - 52 + 1), 2)] for i in range(n + 52 + 12)]
    await admin_conn.execute(
        "INSERT INTO keyword_market_trends (keyword, status, score, direction, series, fetched_at) VALUES ($1, 'ok', 50, 'steady', $2::jsonb, now())",
        keyword, json.dumps(series))
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            from app.models import Product

            product = await db.get(Product, pid)
            loaded = await load_search_series(db, [product])
            assert all(d.weekday() == 0 for d in loaded[pid])
            result = await api.get_product_forecast(pid, current_user=CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db=db)
        assert result.method == "search seasons"
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)


async def _seasonal_product(admin_conn, org, keyword, n=60):
    """A product whose 60 weeks of sales follow a yearly shape, and a stored search series with the same shape a year earlier."""
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Widget', 'manual', 'active', $2::jsonb) RETURNING id",
        org, json.dumps({"search_query": [keyword]}))
    await admin_conn.execute(
        "INSERT INTO product_inventory (product_id, organization_id, current_stock, lead_time_days, safety_stock_days, moq, stock_as_of) VALUES ($1, $2, 100, 28, 14, 1, now())",
        pid, org)
    today = datetime.now(timezone.utc).date()
    this_monday = today - timedelta(days=today.weekday())
    first = this_monday - timedelta(weeks=n)
    for row in _rows([round(40 * _season(i)) for i in range(n)], this_monday):
        await admin_conn.execute(
            "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
            org, pid, row["sale_date"], row["units_sold"], f"{pid}:{row['sale_date']}")
    series = [[(first - timedelta(weeks=52) + timedelta(weeks=i)).isoformat(), round(50 * _season(i - 52), 2)] for i in range(n + 52 + 12)]
    await admin_conn.execute(
        "INSERT INTO keyword_market_trends (keyword, status, score, direction, series, fetched_at) VALUES ($1, 'ok', 50, 'steady', $2::jsonb, now())",
        keyword, json.dumps(series))
    return pid


async def test_the_monday_snapshot_saves_search_season_forecasts(admin_conn, make_org):
    from app.tasks.forecasting import snapshot_forecasts

    org, keyword = await make_org(), f"seasonal widget {uuid.uuid4().hex[:6]}"
    pid = await _seasonal_product(admin_conn, org, keyword)
    try:
        await snapshot_forecasts()
        methods = {r["method"] for r in await admin_conn.fetch("SELECT method FROM product_forecasts WHERE product_id = $1", pid)}
        assert methods == {"search seasons"}
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)


async def test_the_restock_rate_comes_from_the_search_shaped_forecast(admin_conn, make_org):
    from app.tasks.purchase_recommendation import _compute_org

    org, keyword = await make_org(), f"seasonal widget {uuid.uuid4().hex[:6]}"
    pid = await _seasonal_product(admin_conn, org, keyword)
    try:
        params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE version = 'v3.1'"))
        await _compute_org(str(org), "v3.1", params, None)
        rate = float(await admin_conn.fetchval("SELECT weekly_rate FROM purchase_recommendations WHERE product_id = $1", pid))
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            from app.models import Product
            from app.product_forecasts import forecast_product, load_inputs

            rows, stockouts = await load_inputs(db, [pid])
            shaped = forecast_product(rows, stockouts, pid, search=await load_search_series(db, [await db.get(Product, pid)]))
        assert shaped["method"] == "search seasons" and rate == pytest.approx(shaped["baseline_weekly"], abs=0.01)
    finally:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)
