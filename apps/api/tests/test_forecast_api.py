"""The forecast endpoints against the database: the product forecast, stockouts, accuracy and forecast-vs-actual, the
weekly buy list with its CSV and overrides, the Monday snapshot job, isolation between clients, and role checks."""

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from fastapi import HTTPException

from app.auth.dependencies import CurrentUser
from app.auth.session import issue_app_token
from app.db import fresh_worker_session, set_tenant
from app.routers import forecasting as api
from app.tasks import forecasting as snapshot_job

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
# 30 weeks of sales that ended last Sunday
FIRST = THIS_MONDAY - timedelta(weeks=30)


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, name="Kashmir Willow Cricket Bat", weekly=80, weeks=30, stock=200, lead=28, rate=None, status="active", rec_qty=None, risk="WARNING"):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, $2, $3, 'manual', $4) RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}", status)
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq) VALUES ($1, $2, $3, $4, $5, 14, 100)",
            pid, org_id, stock, rate, lead)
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

    def user(org_id, role="client_admin"):
        return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role=role)

    async def real_user(org_id, role="client_admin"):
        """A user row that exists (an override records who made it)."""
        uid = await admin_conn.fetchval(
            "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
            org_id, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
        return CurrentUser(user_id=uid, organization_id=org_id, role=role)

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "user": staticmethod(user), "real_user": staticmethod(real_user)})


async def call(org_id, fn, *args, **kwargs):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await fn(*args, db=db, **kwargs)


# --- one product's forecast ---------------------------------------------------------------------------------------


async def test_a_product_with_sales_gets_a_forecast_with_what_the_restock_used(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, rec_qty=500)
    result = await call(org, api.get_product_forecast, pid, current_user=world.user(org))
    assert result.state == "ready" and len(result.forecast) == 12 and result.weeks_of_history == 30
    assert result.baseline_weekly == pytest.approx(80, abs=4) and result.method
    assert result.accuracy["wmape"] is not None and result.accuracy["test_weeks"] == 10
    assert result.restock == {"rate_source": "sales", "weekly_rate": 80.0, "recommended_qty": 500, "risk_level": "WARNING"}
    assert result.trend_adjustment["multiplier"] == 1.0 and result.trend_adjustment["trend_driven"] is False


async def test_too_little_or_old_sales_say_so_instead_of_guessing(world):
    org = await world.org()
    few = await world.product(org, weeks=6)
    old = await world.product(org, weeks=30)
    from app.models import SalesHistory  # shift every sale of `old` a year into the past

    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        for row in (await db.execute(__import__("sqlalchemy").select(SalesHistory).where(SalesHistory.product_id == old))).scalars():
            row.sale_date = row.sale_date - timedelta(days=365)
        await db.commit()
    thin = await call(org, api.get_product_forecast, few, current_user=world.user(org))
    assert (thin.state, thin.weeks_of_history, thin.weeks_needed, thin.forecast) == ("insufficient", 6, 6, [])
    stale = await call(org, api.get_product_forecast, old, current_user=world.user(org))
    assert stale.state == "stale" and stale.age_days > 300 and stale.forecast == [] and stale.data_through


async def test_market_ideas_and_other_clients_products_are_not_found(world):
    org_a, org_b = await world.org(), await world.org()
    idea = await world.product(org_a, status="watchlist")
    mine = await world.product(org_a)
    with pytest.raises(HTTPException) as err:
        await call(org_a, api.get_product_forecast, idea, current_user=world.user(org_a))
    assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        await call(org_b, api.get_product_forecast, mine, current_user=world.user(org_b))  # B asks about A's product
    assert err.value.status_code == 404


# --- stockouts ----------------------------------------------------------------------------------------------------


async def test_a_stockout_period_changes_the_forecast_and_can_be_removed(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    # sales dipped to 10 a week for 3 weeks because the product was out of stock
    dip_start = THIS_MONDAY - timedelta(weeks=12)
    await admin_conn.execute("UPDATE sales_history SET units_sold = 1 WHERE product_id = $1 AND sale_date >= $2 AND sale_date < $3", pid, dip_start, dip_start + timedelta(weeks=3))
    before = await call(org, api.get_product_forecast, pid, current_user=world.user(org))
    marked = await call(org, api.add_stockout, pid, api.StockoutIn(start_date=dip_start, end_date=dip_start + timedelta(weeks=3, days=-1), note="supplier delay"), current_user=world.user(org))
    after = await call(org, api.get_product_forecast, pid, current_user=world.user(org))
    assert after.quality["stockout_weeks_adjusted"] == 3 and before.quality["stockout_weeks_adjusted"] == 0
    assert [(s.id, s.note) for s in after.stockouts] == [(marked.id, "supplier delay")]
    assert all(point["clean"] > 60 for point in after.history if point["week_start"] >= dip_start.isoformat() and point["week_start"] < (dip_start + timedelta(weeks=3)).isoformat())
    await call(org, api.delete_stockout, pid, marked.id, current_user=world.user(org))
    assert (await call(org, api.get_product_forecast, pid, current_user=world.user(org))).stockouts == []


@pytest.mark.parametrize("payload,reason", [
    (dict(start_date=TODAY + timedelta(days=2)), "future"),
    (dict(start_date=TODAY, end_date=TODAY - timedelta(days=1)), "before"),
    (dict(start_date=TODAY - timedelta(days=500)), "at most"),
])
async def test_a_stockout_that_makes_no_sense_is_refused(world, payload, reason):
    org = await world.org()
    pid = await world.product(org, weeks=2)
    with pytest.raises(HTTPException) as err:
        await call(org, api.add_stockout, pid, api.StockoutIn(**payload), current_user=world.user(org))
    assert err.value.status_code == 422 and reason in err.value.detail


# --- accuracy and forecast vs actual --------------------------------------------------------------------------------


async def test_portfolio_accuracy_pools_every_product_and_counts_those_not_ready(world):
    org = await world.org()
    big = await world.product(org, name="Big seller", weekly=400)
    small = await world.product(org, name="Slow seller", weekly=20)
    await world.product(org, name="New thing", weeks=5)
    result = await call(org, api.get_forecast_accuracy, current_user=world.user(org))
    p = result.portfolio
    assert (p["products_with_sales"], p["ready"], p["insufficient"], p["stale"]) == (3, 2, 1, 0)
    ready = [e for e in result.products if e["state"] == "ready"]
    assert {e["product_name"] for e in ready} == {"Big seller", "Slow seller"}
    assert p["wmape"] is not None and 0 <= p["wmape"] < 0.2  # steady sales: forecast well
    assert [e["state"] for e in result.products] == ["ready", "ready", "insufficient"]  # ready ones first
    assert result.reconciliation["weeks"] == [] and "every Monday" in result.reconciliation["note"]
    del big, small


async def test_the_monday_job_saves_a_forecast_and_the_week_can_later_be_compared_with_what_sold(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80)
    await snapshot_job.snapshot_forecasts()
    rows = await admin_conn.fetch("SELECT made_on, week_start, units, method FROM product_forecasts WHERE product_id = $1 ORDER BY week_start", pid)
    assert len(rows) == 12 and {r["made_on"] for r in rows} == {THIS_MONDAY} and rows[0]["week_start"] == THIS_MONDAY
    await snapshot_job.snapshot_forecasts()  # the same Monday again replaces, it does not add
    assert await admin_conn.fetchval("SELECT count(*) FROM product_forecasts WHERE product_id = $1", pid) == 12

    # Pretend this forecast was made 3 weeks ago, so last week is a finished week with a forecast made well before it.
    await admin_conn.execute("UPDATE product_forecasts SET made_on = made_on - 21, week_start = week_start - 21 WHERE product_id = $1", pid)
    result = await call(org, api.get_forecast_accuracy, current_user=world.user(org))
    weeks = result.reconciliation["weeks"]
    assert weeks and all(w["products"] == 1 for w in weeks)
    # The weeks 3 ago to 1 ago have forecasts (made_on = 3 weeks ago) and sales (80 a week); each forecast is about 80.
    assert all(w["forecast"] == pytest.approx(80, abs=8) and w["actual"] == pytest.approx(80, abs=3) for w in weeks)
    assert result.reconciliation["wmape"] is not None and result.reconciliation["wmape"] < 0.15 and result.reconciliation["products"] == 1


# --- the buy list ----------------------------------------------------------------------------------------------------


async def test_the_buy_list_says_what_to_order_how_many_and_by_when_most_urgent_first(world):
    org = await world.org()
    urgent = await world.product(org, name="Running out", stock=40, lead=28, rec_qty=700, risk="CRITICAL")  # runs out in about 3 days
    later = await world.product(org, name="Plenty left", stock=2000, lead=28, rec_qty=100, risk="OK")
    await world.product(org, name="No order needed", stock=5000, rec_qty=0, risk="OK")
    listing = await call(org, api.get_buy_list, include_all=False, current_user=world.user(org))
    assert [i["product_name"] for i in listing.items] == ["Running out", "Plenty left"]  # the no-order product is left out
    first, second = listing.items
    assert (first["urgency"], first["risk_level"], first["recommended_qty"], first["order_qty"]) == ("now", "CRITICAL", 700, 700)
    assert first["weeks_of_cover"] == pytest.approx(0.5, abs=0.1) and first["days_until_order"] <= 0
    assert first["order_by"] <= TODAY.isoformat()
    assert second["urgency"] == "later" and second["days_until_order"] > 30 and second["weeks_of_cover"] == pytest.approx(25, abs=1)
    assert "Routine reorder" in first["why"] and first["rate_source"] == "sales"
    assert listing.counts["now"] == 1 and listing.counts["later"] == 1 and listing.counts["total"] == 2
    everything = await call(org, api.get_buy_list, include_all=True, current_user=world.user(org))
    assert len(everything.items) == 3
    del urgent, later


async def test_the_csv_is_the_buy_list_as_a_spreadsheet_and_cannot_run_formulas(world):
    org = await world.org()
    await world.product(org, name='=HYPERLINK("http://evil.example","click")', stock=40, rec_qty=700, risk="CRITICAL")
    await world.product(org, name="Plain Mug", stock=40, rec_qty=300, risk="WARNING")
    await world.product(org, name="No order", stock=9000, rec_qty=0, risk="OK")
    response = await call(org, api.export_buy_list, supplier=None, current_user=world.user(org))
    assert response.media_type.startswith("text/csv") and "buy-list-" in response.headers["content-disposition"]
    text = response.body.decode("utf-8")
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    assert rows[0][:6] == ["Supplier", "SKU", "Product", "Order quantity", "Recommended quantity", "Order by"]
    assert len(rows) == 3  # header + the two products that need an order
    names = {r[2] for r in rows[1:]}
    assert "'=HYPERLINK(\"http://evil.example\",\"click\")" in names and "Plain Mug" in names  # the formula is neutralised


async def test_one_suppliers_order_is_its_own_spreadsheet(world, admin_conn):
    org = await world.org()
    acme = [await world.product(org, name=n, stock=40, rec_qty=300, risk="CRITICAL") for n in ("Bat", "Gloves")]
    zeta = await world.product(org, name="Ball", stock=40, rec_qty=200, risk="CRITICAL")
    await world.product(org, name="Pads", stock=40, rec_qty=100, risk="CRITICAL")  # no supplier set
    for pid, name in ((acme[0], "Acme Sports"), (acme[1], "acme sports"), (zeta, "Zeta")):
        await admin_conn.execute("UPDATE product_inventory SET supplier = $2 WHERE product_id = $1", pid, name)

    listing = await call(org, api.get_buy_list, include_all=False, current_user=world.user(org))
    assert {i["product_name"]: i["supplier"] for i in listing.items} == {"Bat": "Acme Sports", "Gloves": "acme sports", "Ball": "Zeta", "Pads": None}

    def rows(response):
        return list(csv.reader(io.StringIO(response.body.decode("utf-8").lstrip("﻿"))))[1:]

    only_acme = await call(org, api.export_buy_list, supplier="ACME SPORTS", current_user=world.user(org))  # case ignored
    assert sorted(r[2] for r in rows(only_acme)) == ["Bat", "Gloves"]
    assert 'filename="buy-list-ACME-SPORTS-' in only_acme.headers["content-disposition"]
    unset = await call(org, api.export_buy_list, supplier="", current_user=world.user(org))
    assert [r[2] for r in rows(unset)] == ["Pads"] and "buy-list-no-supplier-" in unset.headers["content-disposition"]
    everyone = await call(org, api.export_buy_list, supplier=None, current_user=world.user(org))
    assert len(rows(everyone)) == 4


async def test_a_changed_quantity_is_kept_with_its_reason_and_shows_on_the_list(world):
    org = await world.org()
    pid = await world.product(org, stock=40, rec_qty=700, risk="CRITICAL")
    me = await world.real_user(org)
    saved = await call(org, api.set_override, pid, api.OverrideIn(qty=400, reason="Supplier minimum is 400 this month"), current_user=me)
    assert (saved["recommended_qty"], saved["override_qty"]) == (700, 400)
    row = (await call(org, api.get_buy_list, include_all=False, current_user=world.user(org))).items[0]
    assert (row["recommended_qty"], row["order_qty"]) == (700, 400)
    assert row["override"]["reason"] == "Supplier minimum is 400 this month" and row["override"]["was"] == 700
    await call(org, api.set_override, pid, api.OverrideIn(qty=500, reason="Changed my mind"), current_user=me)  # the latest stands
    assert (await call(org, api.get_buy_list, include_all=False, current_user=world.user(org))).items[0]["order_qty"] == 500
    text = (await call(org, api.export_buy_list, supplier=None, current_user=world.user(org))).body.decode("utf-8")
    assert "Changed my mind" in text


async def test_a_changed_quantity_stops_applying_once_the_stock_is_updated(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock=40, rec_qty=700, risk="CRITICAL")
    await call(org, api.set_override, pid, api.OverrideIn(qty=400, reason="Supplier minimum is 400 this month"), current_user=await world.real_user(org))
    await admin_conn.execute("UPDATE product_inventory SET current_stock = 640 WHERE product_id = $1", pid)  # the order arrived
    row = (await call(org, api.get_buy_list, include_all=True, current_user=world.user(org))).items[0]
    assert (row["order_qty"], row["override"]) == (700, None)
    text = (await call(org, api.export_buy_list, supplier=None, current_user=world.user(org))).body.decode("utf-8")
    assert "Supplier minimum" not in text
    assert (await call(org, api.get_overrides, current_user=world.user(org))).summary["total"] == 1  # still kept and judged later


async def test_a_changed_quantity_stops_applying_once_the_recommendation_moves(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock=40, rec_qty=700, risk="CRITICAL")
    await call(org, api.set_override, pid, api.OverrideIn(qty=400, reason="Cash is tight"), current_user=await world.real_user(org))
    await admin_conn.execute("UPDATE purchase_recommendations SET recommended_qty = 900 WHERE product_id = $1", pid)
    row = (await call(org, api.get_buy_list, include_all=False, current_user=world.user(org))).items[0]
    assert (row["recommended_qty"], row["order_qty"], row["override"]) == (900, 900, None)
    await admin_conn.execute("UPDATE purchase_recommendations SET recommended_qty = 0 WHERE product_id = $1", pid)
    assert (await call(org, api.get_buy_list, include_all=False, current_user=world.user(org))).items == []  # nothing to order now


async def test_an_override_for_a_product_with_no_recommendation_is_refused(world):
    org = await world.org()
    pid = await world.product(org)  # no recommendation row
    with pytest.raises(HTTPException) as err:
        await call(org, api.set_override, pid, api.OverrideIn(qty=10, reason="because"), current_user=world.user(org))
    assert err.value.status_code == 409


async def test_overrides_are_judged_once_the_days_they_covered_have_passed(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=70, rec_qty=500)  # sells 10 a day
    decided = datetime.now(timezone.utc) - timedelta(days=60)

    async def old_override(recommended, override, horizon=30, stock=100, safety=40):
        await admin_conn.execute(
            "INSERT INTO purchase_overrides (organization_id, product_id, recommended_qty, override_qty, reason, stock_at_decision, safety_stock_units, horizon_days, created_at) "
            "VALUES ($1, $2, $3, $4, 'test', $5, $6, $7, $8)", org, pid, recommended, override, stock, safety, horizon, decided)

    # Over the 30 days after it, 300 sold: the order needed was 300 + 40 safety - 100 on hand = 240.
    await old_override(recommended=500, override=250)  # the override (250) is closer to 240 than 500 is
    await old_override(recommended=260, override=100)  # the recommendation is closer
    await old_override(recommended=240, override=240)  # identical
    await admin_conn.execute(
        "INSERT INTO purchase_overrides (organization_id, product_id, recommended_qty, override_qty, reason, stock_at_decision, safety_stock_units, horizon_days) "
        "VALUES ($1, $2, 300, 100, 'recent', 50, 20, 60)", org, pid)  # made just now, 60 days to cover: still pending
    result = await call(org, api.get_overrides, current_user=world.user(org))
    s = result.summary
    assert (s["total"], s["evaluated"], s["override_closer"], s["recommendation_closer"], s["same"], s["pending"]) == (4, 3, 1, 1, 1, 1)
    evaluated = [i for i in result.items if i["status"] == "evaluated"]
    assert {i["needed"] for i in evaluated} == {240}
    assert {i["winner"] for i in evaluated} == {"override", "recommendation", "same"}


async def test_an_override_is_judged_on_the_day_its_covered_days_end_and_not_a_day_before(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=70, rec_qty=500)
    decided = datetime.now(timezone.utc) - timedelta(days=30)
    for horizon in (30, 31):  # 30 days from 30 days ago is today: all of its days are over. 31 still has today to go
        await admin_conn.execute(
            "INSERT INTO purchase_overrides (organization_id, product_id, recommended_qty, override_qty, reason, stock_at_decision, safety_stock_units, horizon_days, created_at) "
            "VALUES ($1, $2, 500, 250, 'test', 100, 40, $3, $4)", org, pid, horizon, decided)
    result = await call(org, api.get_overrides, current_user=world.user(org))
    status_by_horizon = {(date.fromisoformat(i["evaluated_on"]) - date.fromisoformat(i["decided_on"])).days: i["status"] for i in result.items}
    assert status_by_horizon == {30: "evaluated", 31: "pending"}


@pytest.mark.parametrize("days,expected", [
    (None, "none"), (-5, "now"), (0, "now"), (1, "this_week"), (7, "this_week"), (8, "this_month"), (30, "this_month"), (31, "later"),
])
def test_how_urgent_an_order_is_by_the_days_left_to_place_it(days, expected):
    assert api._urgency(days) == expected


# --- who can do what over HTTP --------------------------------------------------------------------------------------


async def test_a_viewer_can_read_but_not_change_anything(world, admin_conn, asgi_app):
    org = await world.org()
    pid = await world.product(org, stock=40, rec_qty=700, risk="CRITICAL")
    viewer = issue_app_token((await world.real_user(org, "viewer")).user_id, org, "viewer")
    editor = issue_app_token((await world.real_user(org, "client_manager")).user_id, org, "client_manager")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
        assert (await client.get("/buy-list", headers=h(viewer))).status_code == 200
        assert (await client.get(f"/products/{pid}/forecast", headers=h(viewer))).status_code == 200
        csv_response = await client.get("/buy-list/export.csv", headers=h(viewer))
        assert csv_response.status_code == 200 and csv_response.headers["content-type"].startswith("text/csv")
        body = {"qty": 100, "reason": "just because"}
        assert (await client.post(f"/buy-list/{pid}/override", json=body, headers=h(viewer))).status_code == 403
        assert (await client.post(f"/products/{pid}/stockouts", json={"start_date": TODAY.isoformat()}, headers=h(viewer))).status_code == 403
        assert (await client.post(f"/buy-list/{pid}/override", json=body, headers=h(editor))).status_code == 201
        assert (await client.post(f"/buy-list/{pid}/override", json={"qty": -1, "reason": "x"}, headers=h(editor))).status_code == 422
        assert (await client.get("/buy-list")).status_code in (401, 403)  # no sign-in
