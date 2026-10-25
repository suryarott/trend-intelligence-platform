"""Scorecard soundness fixes (2026-10-25), from the 2026-10-23 review:

  - each order decision counts once: twelve Mondays restating the same advice are not twelve decisions;
  - a recommendation made on a stock count over a week old gets no verdict;
  - a forecast week the product was out of stock most of is not scored as a miss;
  - a week only counts as over in the data once every sales source still in use reaches it;
  - deleting a product keeps (unlinked) what we said about it, and its unscored rows are neither scored nor waiting;
  - a trend surge is raised again only when the uplift has grown, not every 28 days while it stays high;
  - the Monday email says when an order rests on an old stock count."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.demand_sensing import TREND_STEP, detect_trend_surge
from app.outcome_ledger import out_of_stock_week, score_due_outcomes, scored_rows
from app.outcomes import accuracy_record, judged_decisions, recommendation_scorecard
from app.product_forecasts import reconcile, sales_coverage
from app.routers import forecasting as api
from app.tasks.reports import _stale_stock_line

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())


# --- pure ------------------------------------------------------------------------------------------------------


def _rec(product, start, end_weeks=10, verdict="right_sized", stock_age_days=None):
    window_start = date(2026, 1, 5) + timedelta(weeks=start)
    return {
        "verdict": verdict, "recommended_qty": 100, "needed_units": 100, "rate_source": "sales", "trend_driven": False,
        "organization_id": "org", "product_id": product, "window_start": window_start, "window_end": window_start + timedelta(weeks=end_weeks),
        "stock_as_of": None if stock_age_days is None else datetime.combine(window_start - timedelta(days=stock_age_days), datetime.min.time(), timezone.utc),
    }


def test_weekly_restatements_of_the_same_advice_count_as_one_decision():
    rows = [_rec("a", w) for w in range(12)]  # twelve Mondays, each covering ten weeks
    kept, aside = judged_decisions(rows)
    # weeks 0 and 10 start fresh decisions (week 10 begins as week 0's ten weeks end); 1-9 and 11 repeat them
    assert [r["window_start"] for r in kept] == [rows[0]["window_start"], rows[10]["window_start"]]
    assert aside == {"repeats": 10, "stale_stock": 0}


def test_each_product_is_its_own_run_and_deleted_products_cannot_be_told_apart():
    rows = [_rec("a", 0), _rec("a", 1), _rec("b", 1), _rec(None, 0), _rec(None, 1)]
    kept, aside = judged_decisions(rows)
    assert sorted(str(r["product_id"]) for r in kept) == ["None", "None", "a", "b"] and aside["repeats"] == 1


def test_a_recommendation_on_a_stock_count_over_a_week_old_gets_no_verdict():
    rows = [_rec("a", 0, stock_age_days=8), _rec("b", 0, stock_age_days=7), _rec("c", 0, stock_age_days=None)]
    kept, aside = judged_decisions(rows)
    assert sorted(r["product_id"] for r in kept) == ["b", "c"] and aside == {"repeats": 0, "stale_stock": 1}


def test_a_stale_monday_does_not_hide_the_next_fresh_one():
    rows = [_rec("a", 0, stock_age_days=30), _rec("a", 1, stock_age_days=0)]
    kept, aside = judged_decisions(rows)
    assert [r["window_start"] for r in kept] == [rows[1]["window_start"]] and aside == {"repeats": 0, "stale_stock": 1}


def test_the_scorecard_and_the_record_pool_decisions_and_say_what_they_set_aside():
    rows = [_rec("a", w, verdict="too_little" if w else "right_sized") for w in range(5)]  # 1 decision, 4 repeats
    card = recommendation_scorecard(rows)
    assert (card["scored"], card["right_sized"], card["too_little"], card["repeats"], card["pct_right"]) == (1, 1, 0, 4, 1.0)
    record = accuracy_record([], rows)
    assert (record["judged"], record["weeks"], record["repeats"]) == (1, 1, 4)


def test_rows_without_the_new_fields_are_all_kept():
    rows = [{"verdict": "right_sized", "recommended_qty": 1, "needed_units": 1, "rate_source": "sales", "trend_driven": False}] * 3
    assert recommendation_scorecard(rows)["scored"] == 3


@pytest.mark.parametrize("periods,expected", [
    ([], False),
    ([(date(2026, 10, 5), date(2026, 10, 9))], True),  # Mon-Fri: 5 of 7 days
    ([(date(2026, 10, 5), date(2026, 10, 8))], False),  # 4 days: partly out, still a demand reading
    ([(date(2026, 10, 1), None)], True),  # still out of stock
    ([(date(2026, 10, 5), date(2026, 10, 6)), (date(2026, 10, 9), date(2026, 10, 11))], True),  # 2 + 3 days
])
def test_a_week_mostly_out_of_stock(periods, expected):
    assert out_of_stock_week(periods, date(2026, 10, 5)) is expected


def test_a_trend_surge_is_news_when_it_first_passes_the_bar_or_grows_since_the_last_one():
    assert detect_trend_surge(1.3, True, "Pickleball", None)["headline"].startswith("“Pickleball” is lifting demand:")
    assert detect_trend_surge(1.3, True, "Pickleball", 1.3) is None  # the same news again
    assert detect_trend_surge(1.3 + TREND_STEP - 0.01, True, "Pickleball", 1.3) is None
    grown = detect_trend_surge(1.3 + TREND_STEP, True, "Pickleball", 1.3)
    assert grown is not None and "lifting demand further" in grown["headline"]
    assert detect_trend_surge(1.2, True, "Pickleball", None) is None  # under the bar


def test_the_monday_email_warns_when_an_order_rests_on_an_old_stock_count():
    assert _stale_stock_line([{"stock_stale": False}]) == ""
    assert "1 of these orders rests on a stock count over a week old" in _stale_stock_line([{"stock_stale": True}, {"stock_stale": False}])
    assert "2 of these orders rest on" in _stale_stock_line([{"stock_stale": True}, {"stock_stale": True}])


# --- against the database ---------------------------------------------------------------------------------------


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id):
        return await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")

    async def sales(org_id, pid, first: date, last: date, source="csv_upload", units=10):
        day = first
        while day <= last:
            await admin_conn.execute(
                "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, $5, $6)",
                org_id, pid, day, units, source, f"{pid}:{source}:{day}")
            day += timedelta(days=1)

    async def forecast_row(org_id, pid, made_on, week_start, units=70):
        await admin_conn.execute(
            "INSERT INTO product_forecasts (organization_id, product_id, made_on, week_start, units, low, high, method, naive_units, engine_version, basis, step) "
            "VALUES ($1, $2, $3, $4, $5, 50, 90, 'trend', 70, 'df-1', 'own', 1)", org_id, pid, made_on, week_start, units)

    async def in_session(org_id, fn, *args):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            out = await fn(db, *args)
            await db.commit()
            return out

    yield type("W", (), {k: staticmethod(v) for k, v in dict(org=make_org, product=product, sales=sales, forecast_row=forecast_row, in_session=in_session).items()})


async def test_coverage_waits_for_every_source_still_in_use_and_ignores_one_that_stopped(world):
    org = await world.org()
    pid = await world.product(org)
    await world.sales(org, pid, TODAY - timedelta(days=20), TODAY - timedelta(days=9), source="csv_upload")
    await world.sales(org, pid, TODAY - timedelta(days=20), TODAY, source="shopify")
    assert await world.in_session(org, sales_coverage, TODAY) == TODAY - timedelta(days=9)  # the CSV holds it back
    assert await world.in_session(org, sales_coverage, TODAY + timedelta(days=40)) == TODAY  # 49 days silent: the CSV has stopped


async def test_a_week_only_one_source_reaches_is_not_scored_as_nothing_sold(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    week = THIS_MONDAY - timedelta(weeks=2)
    await world.sales(org, pid, week - timedelta(weeks=4), week - timedelta(days=1), source="csv_upload")  # the file stops before the week
    await world.sales(org, pid, week - timedelta(weeks=4), TODAY, source="shopify")
    await world.forecast_row(org, pid, week - timedelta(weeks=1), week)
    result = await world.in_session(org, lambda db: score_due_outcomes(db, org, TODAY))
    assert result["forecast_weeks_scored"] == 0 and result["sales_through"] == (week - timedelta(days=1)).isoformat()
    # the same through the accuracy tab's forecast-vs-actual
    assert await world.in_session(org, lambda db: reconcile(db, today=TODAY)) == []


async def test_a_week_the_product_was_mostly_out_of_stock_is_left_out_of_the_scorecard(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    weeks = [THIS_MONDAY - timedelta(weeks=n) for n in (3, 2)]
    await world.sales(org, pid, weeks[0] - timedelta(weeks=2), TODAY)
    for w in weeks:
        await world.forecast_row(org, pid, w - timedelta(weeks=1), w)
    assert (await world.in_session(org, lambda db: score_due_outcomes(db, org, TODAY)))["forecast_weeks_scored"] == 2
    # the client enters the stockout AFTER the weeks were scored: it still takes that week out of the pooled figures
    await admin_conn.execute("INSERT INTO product_stockouts (organization_id, product_id, start_date, end_date) VALUES ($1, $2, $3, $4)",
                             org, pid, weeks[1], weeks[1] + timedelta(days=5))
    forecast_rows, _ = await world.in_session(org, lambda db: scored_rows(db, TODAY - timedelta(weeks=26), TODAY - timedelta(weeks=52)))
    assert [r["week_start"] for r in forecast_rows] == [weeks[0]]
    assert await admin_conn.fetchval("SELECT count(*) FROM forecast_week_outcomes WHERE product_id = $1", pid) == 2  # the ledger keeps both


async def test_a_deleted_products_unscored_rows_are_neither_scored_nor_waiting(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    week = THIS_MONDAY - timedelta(weeks=2)
    await world.forecast_row(org, pid, week - timedelta(weeks=1), week)
    other = await world.product(org)
    await world.sales(org, other, week - timedelta(weeks=2), TODAY)  # the organization's data covers the week
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await db.execute(__import__("sqlalchemy").text("DELETE FROM products WHERE id = :id"), {"id": pid})
        await db.commit()
    assert await admin_conn.fetchval("SELECT count(*) FROM product_forecasts WHERE organization_id = $1 AND product_id IS NULL", org) == 1
    assert (await world.in_session(org, lambda db: score_due_outcomes(db, org, TODAY)))["forecast_weeks_scored"] == 0  # not "sold nothing"
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        card = await api.get_scorecard(current_user=CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db=db)
    assert card.waiting["forecast_weeks"] == 0


async def test_the_monday_snapshot_keeps_when_its_stock_was_counted(world, admin_conn):
    from app.outcome_ledger import save_recommendation_snapshots

    org = await world.org()
    pid = await world.product(org)
    counted = datetime.now(timezone.utc) - timedelta(days=10)
    await admin_conn.execute(
        "INSERT INTO product_inventory (product_id, organization_id, current_stock, lead_time_days, stock_as_of, stock_source) VALUES ($1, $2, 40, 28, $3, 'csv')",
        pid, org, counted)
    await admin_conn.execute(
        "INSERT INTO purchase_recommendations (product_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
        "risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate) VALUES ($1, $2, 1.0, 400, 100, 460, 'CRITICAL', false, 'v3.1', 'sales', 50)", pid, org)
    await world.in_session(org, lambda db: save_recommendation_snapshots(db, org, THIS_MONDAY))
    kept = await admin_conn.fetchval("SELECT stock_as_of FROM purchase_recommendation_snapshots WHERE product_id = $1", pid)
    assert abs((kept - counted).total_seconds()) < 1


async def test_a_trend_surge_is_not_re_announced_while_the_uplift_holds_but_is_when_it_grows(world, admin_conn, make_trend):
    from app.tasks.demand_sensing import sense_org

    org = await world.org()
    pid = await world.product(org)
    tid = await make_trend("Pickleball paddles")
    await admin_conn.execute(
        "INSERT INTO purchase_recommendations (product_id, organization_id, trend_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, "
        "recommended_qty, risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate) VALUES ($1, $2, $3, 1.3, 400, 100, 460, 'OK', true, 'v3.1', 'typed', 50)",
        pid, org, tid)

    async def sense(day):
        return [e.kind for e in await world.in_session(org, lambda db: sense_org(db, org, day))]

    assert await sense(TODAY) == ["trend_surge"]
    assert await sense(TODAY + timedelta(days=35)) == []  # past the old 28-day quiet period: the same news is not said again
    await admin_conn.execute("UPDATE purchase_recommendations SET demand_uplift_multiplier = 1.5 WHERE product_id = $1", pid)
    assert await sense(TODAY + timedelta(days=14)) == ["trend_surge"]  # it grew: news, even inside the old quiet period
