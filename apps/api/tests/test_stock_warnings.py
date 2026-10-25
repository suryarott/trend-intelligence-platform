"""Running out and too much stock (demand events stockout_risk, overstock_risk), and whether each kind of warning came true
(app/warning_outcomes.py), from the 2026-10-23 review: the early warnings only ever said "demand is up"."""

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.demand_sensing import detect_overstock, detect_stockout_risk
from app.routers import forecasting as api
from app.warning_outcomes import judge, warning_scorecard

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())


# --- running out ------------------------------------------------------------------------------------------------


def test_running_out_before_an_order_could_arrive_is_a_warning():
    event = detect_stockout_risk(on_hand=40, on_order=0, weekly_rate=50, multiplier=1.0, lead_time_days=28)
    assert event["kind"] == "stockout_risk" and event["details"]["days_left"] == 5.6
    assert event["headline"] == "Will run out in about 6 days, before an order placed today could arrive (28 days)."


def test_what_is_on_order_counts_and_a_trend_uplift_shortens_the_time_left():
    assert detect_stockout_risk(40, 300, 50, 1.0, 28) is None  # 340 units last 47 days
    with_order = detect_stockout_risk(40, 100, 50, 1.0, 28)  # 140 units: 19.6 days
    assert with_order is not None and "even with the 100 on order" in with_order["headline"]
    assert detect_stockout_risk(200, 0, 50, 1.0, 28) is None  # 28 days exactly: not before the order arrives
    assert detect_stockout_risk(200, 0, 50, 1.2, 28)["details"]["days_left"] == pytest.approx(23.3, abs=0.1)


@pytest.mark.parametrize("args", [(None, 0, 50, 1.0, 28), (40, 0, 0, 1.0, 28), (40, 0, None, 1.0, 28), (40, 0, 50, 1.0, None)])
def test_no_running_out_warning_without_a_stock_figure_a_rate_or_a_lead_time(args):
    assert detect_stockout_risk(*args) is None


# --- too much ---------------------------------------------------------------------------------------------------


def test_far_more_stock_than_the_coming_weeks_need_is_a_warning_with_its_value():
    # 50 a week, 4 weeks lead + 8 cover = 12 weeks needed (600 units); 1,100 on hand + 100 on order = 24 weeks > 12 + 8
    event = detect_overstock(1100, 100, 50, 1.0, 28, 8, "sales", unit_cost=2.5, currency="USD")
    assert event["kind"] == "overstock_risk"
    assert event["details"] == {"weeks_of_cover": 24.0, "position": 1200, "need_weeks": 12.0, "excess_units": 600, "excess_value": 1500.0, "fading_trend": None}
    assert event["headline"] == "About 24 weeks of stock: 600 units more than the next 12 weeks need (about $1,500.00 at cost)."


def test_the_bar_is_lower_when_a_matched_trend_is_fading():
    assert detect_overstock(800, 0, 50, 1.0, 28, 8, "sales") is None  # 16 weeks: under 12 + 8
    fading = detect_overstock(800, 0, 50, 1.0, 28, 8, "sales", fading_trend="Fidget spinners")
    assert fading is not None and fading["headline"].endswith(", and “Fidget spinners” is fading.")


def test_a_product_that_sells_nothing_is_overstock_only_when_its_own_sales_say_so():
    dead = detect_overstock(300, 0, 0, 1.0, 28, 8, "sales", unit_cost=4.0, currency="INR")
    assert dead["headline"] == "Not selling: 300 units on hand or on order and no recent sales (about ₹1,200.00 at cost)."
    assert detect_overstock(300, 0, 0, 1.0, 28, 8, "typed") is None  # a typed 0 is a guess


def test_no_overstock_warning_without_stock_or_a_lead_time_and_no_value_without_a_cost():
    assert detect_overstock(0, 0, 50, 1.0, 28, 8, "sales") is None
    assert detect_overstock(None, 0, 50, 1.0, 28, 8, "sales") is None
    assert detect_overstock(5000, 0, 50, 1.0, None, 8, "sales") is None
    assert "at cost" not in detect_overstock(5000, 0, 50, 1.0, 28, 8, "sales")["headline"]


# --- did they come true -------------------------------------------------------------------------------------------


def _daily(start: date, days: int, per_day: int) -> dict:
    return {start + timedelta(days=i): per_day for i in range(days)}


START = date(2026, 9, 7)  # a Monday


def test_a_surge_came_true_when_the_next_four_weeks_sold_well_above_the_four_before():
    before = _daily(START - timedelta(weeks=5), 28, 10)  # 280 in the 4 weeks before the surge week
    held = {**before, **_daily(START, 28, 13)}  # 364: +30%
    faded = {**before, **_daily(START, 28, 11)}  # 308: +10%
    coverage = START + timedelta(weeks=4)
    assert judge("sales_surge", START, {}, held, coverage, set()) is True
    assert judge("search_surge", START, {}, faded, coverage, set()) is False
    assert judge("trend_surge", START, {}, held, START + timedelta(days=20), set()) is None  # the four weeks are not over in the data
    assert judge("sales_surge", START, {}, _daily(START, 28, 13), coverage, set()) is None  # nothing before to compare with


def test_running_out_came_true_when_it_ran_out_within_the_lead_time():
    details = {"lead_time_days": 28}
    assert judge("stockout_risk", START, details, {}, START, {START + timedelta(days=20)}) is True  # known before the window ends
    assert judge("stockout_risk", START, details, {}, START + timedelta(days=28), set()) is False
    assert judge("stockout_risk", START, details, {}, START + timedelta(days=27), set()) is None
    assert judge("stockout_risk", START, details, {}, START, {START + timedelta(days=40)}) is None  # outside the window, not over yet


def test_too_much_stock_came_true_when_half_the_extra_was_still_unsold():
    details = {"position": 1200, "excess_units": 600, "need_weeks": 12.0}
    end = START + timedelta(weeks=12)
    assert judge("overstock_risk", START, details, _daily(START, 84, 10), end, set()) is True  # sold 840 <= 1200 - 300
    assert judge("overstock_risk", START, details, _daily(START, 84, 12), end, set()) is False  # sold 1008: most of the extra went
    assert judge("overstock_risk", START, details, _daily(START, 84, 10), end - timedelta(days=2), set()) is None
    assert judge("overstock_risk", START, {"weeks_of_cover": 20}, {}, end, set()) is None  # raised before position was recorded


def test_the_scorecard_counts_per_kind():
    out = {r["kind"]: r for r in warning_scorecard([("sales_surge", True), ("sales_surge", False), ("sales_surge", None), ("stockout_risk", True)])}
    assert out["sales_surge"] == {"kind": "sales_surge", "raised": 3, "judged": 2, "came_true": 1, "pct_true": 0.5}
    assert out["stockout_risk"]["pct_true"] == 1.0 and out["overstock_risk"] == {"kind": "overstock_risk", "raised": 0, "judged": 0, "came_true": 0, "pct_true": None}


# --- against the database -------------------------------------------------------------------------------------


@pytest.fixture
async def world(admin_conn, make_org, make_trend):
    async def product(org_id, stock, rate=50, unit_cost=None, on_order=0, multiplier=1.0, rate_source="typed"):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq, unit_cost, stock_as_of) "
            "VALUES ($1, $2, $3, $4, 28, 14, 10, $5, now())", pid, org_id, stock, rate, unit_cost)
        await admin_conn.execute(
            "INSERT INTO purchase_recommendations (product_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
            "risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate, on_order) VALUES ($1, $2, $3, 400, 100, 0, 'OK', false, 'v3.1', $4, $5, $6)",
            pid, org_id, multiplier, rate_source, rate, on_order)
        return pid

    async def sense(org_id, day=TODAY):
        from app.tasks.demand_sensing import sense_org

        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            events = await sense_org(db, org_id, day)
            await db.commit()
            return [(e.product_id, e.kind, e.headline) for e in events]

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "sense": staticmethod(sense), "trend": staticmethod(make_trend)})


async def test_the_daily_job_raises_running_out_and_too_much_stock_on_the_right_products(world, admin_conn):
    org = await world.org()
    low = await world.product(org, stock=40)
    high = await world.product(org, stock=1200, unit_cost=Decimal("2.50"))
    fine = await world.product(org, stock=500)
    events = await world.sense(org)
    kinds = {(pid, kind) for pid, kind, _ in events}
    assert kinds == {(low, "stockout_risk"), (high, "overstock_risk")}
    assert any("$1,500.00 at cost" in h for _, k, h in events if k == "overstock_risk")
    del fine


async def test_a_fading_matched_trend_lowers_the_overstock_bar(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock=800)  # 16 weeks: fine unless the trend it was bought for is fading
    assert await world.sense(org) == []
    tid = await world.trend("Fidget spinners", lifecycle_stage="DECLINING", status="validated")
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) VALUES ($1, $2, $3, 0.9, 0.9, 0, 1)",
        tid, pid, org)
    events = await world.sense(org, TODAY + timedelta(days=7))
    assert [(k, h.endswith("“Fidget spinners” is fading.")) for _, k, h in events] == [("overstock_risk", True)]


async def test_running_out_is_said_again_after_a_week_but_too_much_stock_only_after_four(world):
    org = await world.org()
    await world.product(org, stock=40)
    await world.product(org, stock=1200)
    assert sorted(k for _, k, _ in await world.sense(org)) == ["overstock_risk", "stockout_risk"]
    assert [k for _, k, _ in await world.sense(org, TODAY + timedelta(days=7))] == ["stockout_risk"]
    assert sorted(k for _, k, _ in await world.sense(org, TODAY + timedelta(days=28))) == ["overstock_risk", "stockout_risk"]


async def test_the_scorecard_says_whether_past_warnings_came_true(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock=40)
    week = THIS_MONDAY - timedelta(weeks=8)
    await admin_conn.execute(
        "INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline, details) VALUES ($1, $2, 'stockout_risk', $3, 'x', $4::jsonb)",
        org, pid, week, '{"lead_time_days": 28}')
    await admin_conn.execute("INSERT INTO product_stockouts (organization_id, product_id, start_date, end_date) VALUES ($1, $2, $3, $4)",
                             org, pid, week + timedelta(days=10), week + timedelta(days=14))
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        card = await api.get_scorecard(current_user=CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db=db)
    row = next(w for w in card.warnings if w["kind"] == "stockout_risk")
    assert (row["raised"], row["judged"], row["came_true"]) == (1, 1, 1)


async def test_a_stock_count_of_zero_also_shows_a_running_out_warning_came_true(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock=40)
    week = THIS_MONDAY - timedelta(weeks=8)
    await admin_conn.execute(
        "INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline, details) VALUES ($1, $2, 'stockout_risk', $3, 'x', $4::jsonb)",
        org, pid, week, '{"lead_time_days": 28}')
    await admin_conn.execute(  # Shopify (or the client) counted none on hand two weeks in
        "INSERT INTO inventory_snapshots (organization_id, product_id, on_hand, source, as_of) VALUES ($1, $2, 0, 'shopify', $3)",
        org, pid, datetime.combine(week + timedelta(days=14), datetime.min.time(), timezone.utc))
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        card = await api.get_scorecard(current_user=CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db=db)
    row = next(w for w in card.warnings if w["kind"] == "stockout_risk")
    assert (row["judged"], row["came_true"]) == (1, 1)
