"""Rule v3.2 (draft, migration 0090): the restock quantity from the forecast's own weeks over lead time + cover (running past 12
weeks when that is longer), and safety stock for a service level from the forecast's range, instead of one flat rate times the
weeks and a fixed number of safety days. From the 2026-10-23 review. Products on a typed rate keep the old maths."""

import json
import math
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.db import fresh_worker_session, set_tenant
from app.product_forecasts import forecast_product, load_inputs
from app.tasks.purchase_recommendation import _compute_org, _compute_recommendation, _forecast_demand, _service_safety

THIS_MONDAY = date.today() - timedelta(days=date.today().weekday())


def _ready(units, low=None, high=None):
    return {"state": "ready", "forecast": [{"week_start": f"w{i}", "units": u, "low": low if low is not None else u, "high": high if high is not None else u}
                                          for i, u in enumerate(units)]}


# --- pure ------------------------------------------------------------------------------------------------------


def test_the_forecasts_own_weeks_are_added_up_over_the_days_an_order_covers():
    assert _forecast_demand(_ready([10] * 12), 8.5) == pytest.approx(85)  # 8 weeks and half the 9th
    assert _forecast_demand(_ready([10, 20, 30, 40]), 4) == pytest.approx(100)  # a ramp, not 4 x the first week
    assert _forecast_demand(_ready([10, 20]), 4) == pytest.approx(70)  # past its last week the last value carries on
    assert _forecast_demand({"state": "insufficient"}, 8) is None and _forecast_demand(None, 8) is None


def test_safety_stock_for_a_service_level_comes_from_the_forecasts_range_over_lead_time_and_a_review_week():
    forecast = _ready([80], low=60, high=100)  # 10th-90th percentile 40 wide: sigma 15.6
    assert _service_safety(forecast, 4, 0.95) == round(1.6449 * (40 / 2.5632) * math.sqrt(5))  # 57
    assert _service_safety(forecast, 4, 0.99) > _service_safety(forecast, 4, 0.95) > _service_safety(forecast, 4, 0.80)
    assert _service_safety(forecast, 12, 0.95) > _service_safety(forecast, 4, 0.95)  # longer lead time: more to cover
    assert _service_safety(_ready([80]), 4, 0.95) == 0  # no spread measured: nothing to cover
    assert _service_safety({"state": "stale"}, 4, 0.95) is None


def test_the_quantity_uses_them_when_given_and_the_old_maths_otherwise():
    inv = SimpleNamespace(current_stock=100, avg_weekly_sell_through=50, lead_time_days=28, safety_stock_days=14, moq=10)
    old = _compute_recommendation(inv, 1.0, 8, 1.15, lead_time_aware=True, weekly_rate=50, rate_source="sales")
    assert (old["projected_demand_units"], old["safety_stock_units"], old["recommended_qty"]) == (600, 100, 600)
    new = _compute_recommendation(inv, 1.2, 8, 1.15, lead_time_aware=True, weekly_rate=50, rate_source="sales", forecast_total=720.0, safety_units=57)
    # (720 forecast x 1.2 uplift) + 57 safety - 100 stock = 821, up to the MOQ of 10
    assert (new["projected_demand_units"], new["safety_stock_units"], new["recommended_qty"]) == (864, 57, 830)


# --- against the database -------------------------------------------------------------------------------------


async def test_v3_2_is_an_inactive_draft_that_adds_only_the_two_switches_to_v3_1(admin_conn):
    rows = {r["version"]: r for r in await admin_conn.fetch("SELECT version, active, params_json::text AS p FROM scoring_rules WHERE version IN ('v3.1', 'v3.2')")}
    assert rows["v3.2"]["active"] is False
    v31, v32 = json.loads(rows["v3.1"]["p"]), json.loads(rows["v3.2"]["p"])
    assert v32["purchase_recommendation"].pop("forecast_shape") is True
    assert v32["purchase_recommendation"].pop("service_level") == 0.95
    assert v32 == v31


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, weekly_by_week, typed_rate=None, lead=28, stock=100):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq, stock_as_of) "
            "VALUES ($1, $2, $3, $4, $5, 14, 1, now())", pid, org_id, stock, typed_rate, lead)
        start = THIS_MONDAY - timedelta(weeks=len(weekly_by_week))
        for w, weekly in enumerate(weekly_by_week):
            for d in range(7):
                await admin_conn.execute(
                    "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                    org_id, pid, start + timedelta(weeks=w, days=d), weekly // 7 + (1 if d < weekly % 7 else 0), f"{pid}:{w}:{d}")
        return pid

    async def run(org_id, version):
        params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE version = $1", version))
        await _compute_org(str(org_id), version, params, None)

    async def rec(pid):
        return await admin_conn.fetchrow("SELECT projected_demand_units, safety_stock_units, recommended_qty, rate_source FROM purchase_recommendations WHERE product_id = $1", pid)

    async def forecast(org_id, pid, horizon):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            rows, stockouts = await load_inputs(db, [pid])
            return forecast_product(rows, stockouts, pid, horizon=horizon)

    yield SimpleNamespace(org=make_org, product=product, run=run, rec=rec, forecast=forecast)


async def test_a_climbing_product_gets_its_climb_in_the_quantity_under_v3_2(world):
    org = await world.org()
    pid = await world.product(org, [20 + 3 * w for w in range(30)])  # climbing 3 units a week
    await world.run(org, "v3.1")
    flat = await world.rec(pid)
    await world.run(org, "v3.2")
    shaped = await world.rec(pid)
    f = await world.forecast(org, pid, 12)
    assert shaped["rate_source"] == "sales"
    assert shaped["projected_demand_units"] == round(_forecast_demand(f, 8 + 4))  # the forecast's own 12 weeks (no trend uplift here)
    assert shaped["safety_stock_units"] == _service_safety(f, 4, 0.95)
    assert flat["projected_demand_units"] != shaped["projected_demand_units"]


async def test_a_long_lead_time_makes_the_forecast_run_past_twelve_weeks(world):
    org = await world.org()
    pid = await world.product(org, [20 + 3 * w for w in range(30)], lead=120)  # 120 days + 8 weeks = 25.1 weeks
    await world.run(org, "v3.2")
    long = await world.forecast(org, pid, 26)
    assert len(long["forecast"]) == 26
    assert (await world.rec(pid))["projected_demand_units"] == round(_forecast_demand(long, 8 + 120 / 7))


async def test_a_typed_rate_keeps_the_old_maths_under_v3_2(world):
    org = await world.org()
    pid = await world.product(org, [], typed_rate=50)  # no sales: the typed rate
    await world.run(org, "v3.2")
    rec = await world.rec(pid)
    assert (rec["rate_source"], rec["projected_demand_units"], rec["safety_stock_units"]) == ("typed", 600, 100)  # (8 + 4) x 50, 14 days


async def test_a_typed_rate_is_not_mixed_with_the_forecast_even_when_a_forecast_exists(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, [80] * 30, typed_rate=50)  # sales say 80 a week, the client typed 50
    params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE version = 'v3.2'"))
    params["purchase_recommendation"]["prefer_sales_rate"] = False  # a rule that keeps the typed rate
    await _compute_org(str(org), "test", params, None)
    rec = await world.rec(pid)
    assert (rec["rate_source"], rec["projected_demand_units"], rec["safety_stock_units"]) == ("typed", 600, 100)
