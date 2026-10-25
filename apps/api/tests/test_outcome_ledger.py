"""The outcome ledger against the database: what the Monday job keeps, when a forecast week or a recommendation is scored,
that a score is written once and never revised, that the app role cannot rewrite history, and the scorecard."""

import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.demand_forecast import ENGINE_VERSION
from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.outcome_ledger import score_due_outcomes
from app.routers import forecasting as api
from app.tasks import forecasting as snapshot_job
from app.tasks import outcomes as outcome_job

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
NEXT_MONDAY = THIS_MONDAY + timedelta(days=7)  # a fixed "today" far enough on that last week's sales have settled


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, name="Kashmir Willow Cricket Bat", weekly=80, weeks=30, stock=200, lead=28, rate=None, rec_qty=None, risk="WARNING", moq=100):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, $2, $3, 'manual', 'active') RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}")
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq) VALUES ($1, $2, $3, $4, $5, 14, $6)",
            pid, org_id, stock, rate, lead, moq)
        start = THIS_MONDAY - timedelta(weeks=weeks)
        for w in range(weeks):
            for d in range(7):
                units = weekly // 7 + (1 if d < weekly % 7 else 0)
                await admin_conn.execute(
                    "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                    org_id, pid, start + timedelta(weeks=w, days=d), units, f"{pid}:{w}:{d}")
        if rec_qty is not None:
            await admin_conn.execute(
                "INSERT INTO purchase_recommendations (product_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
                "risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate) VALUES ($1, $2, 1.0, 640, 160, $3, $4, false, 'v3', 'sales', $5)",
                pid, org_id, rec_qty, risk, weekly)
        return pid

    async def forecast_row(org_id, pid, made_on, week_start, units=80, low=60, high=100, naive=70, step=1):
        await admin_conn.execute(
            "INSERT INTO product_forecasts (organization_id, product_id, made_on, week_start, units, low, high, method, naive_units, engine_version, basis, step) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, 'trend', $8, 'df-1', 'own', $9)", org_id, pid, made_on, week_start, units, low, high, naive, step)

    async def snapshot_row(org_id, pid, snapshot_date, qty, horizon=30, stock=100, safety=40, moq=1):
        return await admin_conn.fetchval(
            "INSERT INTO purchase_recommendation_snapshots (organization_id, product_id, snapshot_date, recommended_qty, risk_level, trend_driven, demand_uplift_multiplier, weekly_rate, "
            "rate_source, stock_at_decision, safety_stock_units, lead_time_days, moq, horizon_days, scoring_rules_version) "
            "VALUES ($1, $2, $3, $4, 'WARNING', false, 1.0, 70, 'sales', $5, $6, 28, $7, $8, 'v3') RETURNING id",
            org_id, pid, snapshot_date, qty, stock, safety, moq, horizon)

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "forecast_row": staticmethod(forecast_row), "snapshot_row": staticmethod(snapshot_row)})


async def run(org_id, fn, *args):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        result = await fn(db, org_id, *args)
        await db.commit()
        return result


def user(org_id):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")


async def call(org_id, fn, *args, **kwargs):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await fn(*args, db=db, **kwargs)


# --- what the Monday job keeps ------------------------------------------------------------------------------------


async def test_the_monday_job_keeps_the_forecast_with_its_yardstick_and_the_recommendation_with_its_basis(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80, stock=200, lead=28, rec_qty=500, moq=100)
    result = await snapshot_job.snapshot_forecasts()
    assert result["recommendations_saved"] >= 1

    forecasts = await admin_conn.fetch("SELECT step, naive_units, engine_version, basis, week_start FROM product_forecasts WHERE product_id = $1 ORDER BY step", pid)
    assert [f["step"] for f in forecasts] == list(range(1, 13))
    assert float(forecasts[0]["naive_units"]) == pytest.approx(80, abs=3) and {f["engine_version"] for f in forecasts} == {ENGINE_VERSION} and {f["basis"] for f in forecasts} == {"own"}

    snap = await admin_conn.fetchrow("SELECT * FROM purchase_recommendation_snapshots WHERE product_id = $1", pid)
    assert (snap["snapshot_date"], snap["recommended_qty"], snap["stock_at_decision"], snap["safety_stock_units"], snap["lead_time_days"], snap["moq"]) == (THIS_MONDAY, 500, 200, 160, 28, 100)
    assert snap["horizon_days"] == 28 + 8 * 7  # the lead time plus the 8 weeks of cover the active rule plans for
    assert (snap["rate_source"], float(snap["weekly_rate"]), snap["scoring_rules_version"]) == ("sales", 80.0, "v3")
    assert snap["forecast_method"] is not None and snap["engine_version"] == ENGINE_VERSION

    await admin_conn.execute("UPDATE purchase_recommendations SET recommended_qty = 900 WHERE product_id = $1", pid)
    await snapshot_job.snapshot_forecasts()  # the same Monday again: the first one stands
    rows = await admin_conn.fetch("SELECT recommended_qty FROM purchase_recommendation_snapshots WHERE product_id = $1", pid)
    assert [r["recommended_qty"] for r in rows] == [500]


async def test_when_a_product_has_several_recommendations_the_snapshot_keeps_the_biggest_ask_as_the_buy_list_shows_it(world, admin_conn, make_trend):
    org = await world.org()
    pid = await world.product(org, weekly=80, rec_qty=300)  # the routine one (no trend)
    trend = await make_trend("Cricket bats")
    await admin_conn.execute(
        "INSERT INTO purchase_recommendations (product_id, trend_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
        "risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate) VALUES ($1, $2, $3, 1.4, 900, 160, 900, 'CRITICAL', true, 'v3', 'sales', 80)", pid, trend, org)
    await snapshot_job.snapshot_forecasts()
    snap = await admin_conn.fetchrow("SELECT recommended_qty, trend_id, trend_driven, risk_level FROM purchase_recommendation_snapshots WHERE product_id = $1", pid)
    assert (snap["recommended_qty"], snap["trend_id"], snap["trend_driven"], snap["risk_level"]) == (900, trend, True, "CRITICAL")


async def test_a_product_with_no_stock_figure_or_no_recommendation_is_not_snapshotted(world, admin_conn):
    org = await world.org()
    no_rec = await world.product(org, name="No recommendation")
    no_stock = await world.product(org, name="No stock figure", rec_qty=300)
    await admin_conn.execute("UPDATE product_inventory SET current_stock = NULL WHERE product_id = $1", no_stock)
    await snapshot_job.snapshot_forecasts()
    assert await admin_conn.fetchval("SELECT count(*) FROM purchase_recommendation_snapshots WHERE product_id = ANY($1)", [no_rec, no_stock]) == 0


# --- scoring forecast weeks -----------------------------------------------------------------------------------------


async def test_forecast_weeks_are_scored_when_over_and_settled_against_the_actual_and_the_plain_average(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80)
    made = THIS_MONDAY - timedelta(weeks=2)
    await world.forecast_row(org, pid, made, THIS_MONDAY - timedelta(weeks=2), step=1)
    await world.forecast_row(org, pid, made, THIS_MONDAY - timedelta(weeks=1), step=2, units=90, low=85, high=95)  # actual 80: out of range
    await world.forecast_row(org, pid, made, THIS_MONDAY, step=3)  # this week: not over yet

    result = await run(org, score_due_outcomes, NEXT_MONDAY)
    assert result["forecast_weeks_scored"] == 2
    rows = await admin_conn.fetch("SELECT week_start, weeks_ahead, forecast, actual, abs_error, naive_abs_error, in_range, scored_on FROM forecast_week_outcomes WHERE product_id = $1 ORDER BY week_start", pid)
    assert [r["weeks_ahead"] for r in rows] == [1, 2]
    first, second = rows
    assert float(first["actual"]) == 80 and float(first["abs_error"]) == 0 and float(first["naive_abs_error"]) == 10 and first["in_range"] is True
    assert float(second["abs_error"]) == 10 and second["in_range"] is False and first["scored_on"] == NEXT_MONDAY

    assert (await run(org, score_due_outcomes, NEXT_MONDAY))["forecast_weeks_scored"] == 0  # each week is scored once


async def test_a_score_is_never_revised_by_sales_uploaded_afterwards(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80)
    await world.forecast_row(org, pid, THIS_MONDAY - timedelta(weeks=3), THIS_MONDAY - timedelta(weeks=2))
    await run(org, score_due_outcomes, NEXT_MONDAY)
    await admin_conn.execute("UPDATE sales_history SET units_sold = units_sold + 5 WHERE product_id = $1", pid)  # a corrected upload
    await run(org, score_due_outcomes, NEXT_MONDAY)
    assert float(await admin_conn.fetchval("SELECT actual FROM forecast_week_outcomes WHERE product_id = $1", pid)) == 80


async def test_a_week_the_sales_data_does_not_reach_is_not_scored_as_nothing_sold(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80)
    await world.forecast_row(org, pid, THIS_MONDAY - timedelta(weeks=4), THIS_MONDAY - timedelta(weeks=3), step=1)
    await world.forecast_row(org, pid, THIS_MONDAY - timedelta(weeks=4), THIS_MONDAY - timedelta(weeks=1), step=3)
    # the client's file stops at the end of the week that began 2 weeks ago
    await admin_conn.execute("DELETE FROM sales_history WHERE product_id = $1 AND sale_date >= $2", pid, THIS_MONDAY - timedelta(weeks=1))
    result = await run(org, score_due_outcomes, NEXT_MONDAY)
    assert result["forecast_weeks_scored"] == 1  # only the week the data covers
    assert await admin_conn.fetchval("SELECT week_start FROM forecast_week_outcomes WHERE product_id = $1", pid) == THIS_MONDAY - timedelta(weeks=3)


async def test_an_organization_with_no_sales_has_nothing_to_score(world):
    org = await world.org()
    assert await run(org, score_due_outcomes, NEXT_MONDAY) == {"forecast_weeks_scored": 0, "recommendations_scored": 0, "sales_through": None}


# --- scoring recommendations -----------------------------------------------------------------------------------------


async def test_recommendations_are_scored_once_the_days_their_order_covered_are_over(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=70)  # 10 a day: over a 30-day window 300 sell, so with 40 safety and 100 on hand 240 were needed
    right = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=12), qty=240)
    much = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=14), qty=700)
    little = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=16), qty=100)
    ran_out = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=18), qty=400)
    await admin_conn.execute("INSERT INTO product_stockouts (organization_id, product_id, start_date, end_date) VALUES ($1, $2, $3, $4)",
                             org, pid, THIS_MONDAY - timedelta(weeks=18) + timedelta(days=5), THIS_MONDAY - timedelta(weeks=18) + timedelta(days=9))
    await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=1), qty=240)  # its 30 days are not over

    result = await run(org, score_due_outcomes, TODAY)
    assert result["recommendations_scored"] == 4
    verdicts = {r["snapshot_id"]: r for r in await admin_conn.fetch("SELECT snapshot_id, verdict, units_sold, needed_units, stockout_days FROM purchase_recommendation_outcomes WHERE product_id = $1", pid)}
    assert verdicts[right]["verdict"] == "right_sized" and verdicts[right]["units_sold"] == 300 and verdicts[right]["needed_units"] == 240
    assert verdicts[much]["verdict"] == "too_much" and verdicts[little]["verdict"] == "too_little"
    assert verdicts[ran_out]["verdict"] == "unclear" and verdicts[ran_out]["stockout_days"] == 5
    assert (await run(org, score_due_outcomes, TODAY))["recommendations_scored"] == 0


async def test_returned_units_do_not_count_as_what_was_needed(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=70)
    snap = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=12), qty=240)
    await admin_conn.execute("UPDATE sales_history SET returned_units = 3 WHERE product_id = $1 AND sale_date >= $2 AND sale_date < $3",
                             pid, THIS_MONDAY - timedelta(weeks=12), THIS_MONDAY - timedelta(weeks=12) + timedelta(days=30))
    await run(org, score_due_outcomes, TODAY)
    assert await admin_conn.fetchval("SELECT units_sold FROM purchase_recommendation_outcomes WHERE snapshot_id = $1", snap) == 300 - 90


# --- the ledger cannot be rewritten ------------------------------------------------------------------------------


@pytest.mark.parametrize("table", ["purchase_recommendation_snapshots", "purchase_recommendation_outcomes", "forecast_week_outcomes"])
async def test_the_app_role_can_read_but_not_change_or_delete_a_ledger_row(world, admin_conn, table):
    org = await world.org()
    pid = await world.product(org, weekly=70)
    snap = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=12), qty=240)
    await world.forecast_row(org, pid, THIS_MONDAY - timedelta(weeks=3), THIS_MONDAY - timedelta(weeks=2))
    await run(org, score_due_outcomes, TODAY)
    del snap
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        assert (await db.execute(text(f"SELECT count(*) FROM {table}"))).scalar() >= 1  # readable
    for statement in (f"UPDATE {table} SET organization_id = organization_id", f"DELETE FROM {table}"):
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            with pytest.raises(Exception, match="permission denied"):
                await db.execute(text(statement))


async def test_deleting_a_product_keeps_its_scored_ledger_rows_unlinked(world, admin_conn):
    """Since migration 0087 deleting a product no longer erases what we said about it and how that turned out: a client could
    otherwise clean the Scorecard by deleting the products we were wrong about. The rows stay, without the product."""
    org = await world.org()
    pid = await world.product(org, weekly=70, weeks=0)  # no sales rows, which would otherwise block the delete
    snap = await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=12), qty=240)
    await admin_conn.execute(
        "INSERT INTO purchase_recommendation_outcomes (organization_id, product_id, snapshot_id, window_start, window_end, units_sold, needed_units, recommended_qty, verdict, scored_on) "
        "VALUES ($1, $2, $3, $4, $5, 1, 1, 1, 'right_sized', $6)", org, pid, snap, THIS_MONDAY - timedelta(weeks=12), THIS_MONDAY - timedelta(weeks=8), TODAY)
    await admin_conn.execute("DELETE FROM purchase_recommendations WHERE product_id = $1", pid)
    await admin_conn.execute("DELETE FROM product_inventory WHERE product_id = $1", pid)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await db.execute(text("DELETE FROM products WHERE id = :id"), {"id": pid})  # as the app role, which has no DELETE right on the ledger
        await db.commit()
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE id = $1", pid) == 0  # the product is gone
    kept = await admin_conn.fetchrow("SELECT product_id, recommended_qty FROM purchase_recommendation_snapshots WHERE id = $1", snap)
    assert (kept["product_id"], kept["recommended_qty"]) == (None, 240)  # the record stays, unlinked
    outcome = await admin_conn.fetchrow("SELECT product_id, verdict FROM purchase_recommendation_outcomes WHERE snapshot_id = $1", snap)
    assert (outcome["product_id"], outcome["verdict"]) == (None, "right_sized")


async def test_one_client_never_sees_anothers_ledger(world, admin_conn):
    mine, theirs = await world.org(), await world.org()
    pid = await world.product(mine, weekly=70)
    await world.forecast_row(mine, pid, THIS_MONDAY - timedelta(weeks=3), THIS_MONDAY - timedelta(weeks=2))
    await run(mine, score_due_outcomes, NEXT_MONDAY)
    own = await call(mine, api.get_scorecard, current_user=user(mine))
    other = await call(theirs, api.get_scorecard, current_user=user(theirs))
    assert own.forecasts["scored_weeks"] == 1
    assert other.forecasts["scored_weeks"] == 0 and other.waiting["forecast_weeks"] == 0


# --- the scorecard ------------------------------------------------------------------------------------------------


async def test_the_scorecard_pools_scored_forecasts_and_recommendations_and_says_what_is_still_waiting(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=70)
    made = THIS_MONDAY - timedelta(weeks=3)
    await world.forecast_row(org, pid, made, THIS_MONDAY - timedelta(weeks=2), units=70, low=60, high=80, naive=60, step=1)
    await world.forecast_row(org, pid, made, THIS_MONDAY - timedelta(weeks=1), units=100, low=90, high=110, naive=60, step=2)
    await world.forecast_row(org, pid, made, THIS_MONDAY, units=70, step=3)  # waiting
    await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=12), qty=240)
    await world.snapshot_row(org, pid, THIS_MONDAY - timedelta(weeks=1), qty=240)  # waiting
    await run(org, score_due_outcomes, NEXT_MONDAY)

    card = await call(org, api.get_scorecard, current_user=user(org))
    f = card.forecasts
    assert (f["scored_weeks"], f["products"]) == (2, 1)
    assert f["wmape"] == pytest.approx(30 / 140, abs=1e-3)  # one week exact, one 30 over, on 140 sold
    assert f["naive_wmape"] == pytest.approx(20 / 140, abs=1e-3) and f["improvement_pct"] == 0  # the plain average did better here
    assert f["range_coverage"] == 0.5 and {r["weeks_ahead"] for r in f["by_weeks_ahead"]} == {1, 2}
    r = card.recommendations
    assert (r["scored"], r["right_sized"], r["pct_right"]) == (1, 1, 1.0)
    assert card.waiting["forecast_weeks"] == 1 and card.waiting["recommendations"] == 1
    assert card.waiting["next_recommendation_verdict_on"] == (THIS_MONDAY - timedelta(weeks=1) + timedelta(days=30 + 2)).isoformat()


async def test_the_scoring_job_runs_over_every_active_organization(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80)
    await world.forecast_row(org, pid, THIS_MONDAY - timedelta(weeks=4), THIS_MONDAY - timedelta(weeks=3))
    result = await outcome_job.score_outcomes()
    assert result["forecast_weeks_scored"] >= 1 and result["organizations_failed"] == 0
    assert await admin_conn.fetchval("SELECT count(*) FROM forecast_week_outcomes WHERE product_id = $1", pid) == 1
