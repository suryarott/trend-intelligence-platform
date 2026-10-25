"""Unit cost (migration 0088): what one unit costs the client, so the Buy List, its CSV and the Monday email say what each order
costs and what the stock on hand and on order is worth. An unknown cost is never counted as free: values that need it are left
out and the gap is counted."""

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import forecasting as buy_api
from app.routers import products as products_api
from app.tasks import reports
from app.tasks.catalog import canonical_header, clean_inventory

TODAY = datetime.now(timezone.utc).date()
START = datetime(2026, 10, 19, tzinfo=timezone.utc)


# --- pure ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("header", ["Unit Cost", "unit_cost", "Cost", "Cost Price", "Landed Cost", "Purchase Price", "COGS", "Cost per unit", "Wholesale Price"])
def test_the_usual_names_for_a_unit_cost_column_are_understood(header):
    assert canonical_header(header) == "unit_cost"


def test_the_selling_price_is_not_taken_for_the_cost():
    assert canonical_header("Unit Price") == "price" and canonical_header("Price") == "price"


@pytest.mark.parametrize("raw,expected", [("$31.50", Decimal("31.50")), ("4,20", Decimal("4.20")), ("1.200,50", Decimal("1200.50")), ("12", Decimal("12.00")), ("", None)])
def test_a_unit_cost_is_read_to_the_cent(raw, expected):
    assert clean_inventory({"unit_cost": raw}).get("unit_cost") == expected


def test_a_negative_or_unreadable_cost_is_refused_with_the_column_named():
    for raw in ("-3", "cheap"):
        with pytest.raises(ValueError, match="unit cost"):
            clean_inventory({"unit_cost": raw})


def _order(name, qty, value, supplier=None, urgency="this_week"):
    return {"product_name": name, "order_qty": qty, "order_value": value, "supplier": supplier, "urgency": urgency, "order_by": "2026-10-24", "why": "Routine reorder."}


def test_the_monday_email_says_what_the_orders_cost_and_what_the_stock_is_worth():
    worth = {"currency": "USD", "stock_value": 12400.0, "on_order_value": 3100.0, "stock_without_cost": 2}
    out = reports._render_html(START, START, [], orders=[_order("Bat", 500, 15750.0, "Acme"), _order("Ball", 100, None, "Acme")], worth=worth)
    assert "These orders cost <strong>$15,750.00</strong> at your unit costs (1 has no unit cost yet)." in out
    assert "Acme</a>: 2 orders, 600 units, $15,750.00" in out
    assert "Your stock on hand is worth $12,400.00 at cost, plus $3,100.00 on order (2 products with stock have no unit cost yet, so not counted)." in out


def test_the_email_shows_the_stock_worth_even_with_no_orders_and_no_values_without_a_currency():
    worth = {"currency": "INR", "stock_value": 5000.0, "on_order_value": 0.0, "stock_without_cost": 0}
    assert "Your stock on hand is worth ₹5,000.00 at cost." in reports._render_html(START, START, [], orders=[], worth=worth)
    out = reports._render_html(START, START, [], orders=[_order("Bat", 500, 15750.0)], worth=None)  # the values section failed
    assert "These orders cost" not in out and "worth" not in out and "Bat" in out


# --- against the database -------------------------------------------------------------------------------------


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, stock=40, unit_cost=None, rec_qty=None, status="active", supplier=None):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, $2, $3, 'manual', $4) RETURNING id",
            org_id, f"P-{uuid.uuid4().hex[:4]}", f"SKU-{uuid.uuid4().hex[:6]}", status)
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq, unit_cost, supplier, stock_as_of) "
            "VALUES ($1, $2, $3, 50, 28, 14, 10, $4, $5, now())", pid, org_id, stock, unit_cost, supplier)
        if rec_qty is not None:
            await admin_conn.execute(
                "INSERT INTO purchase_recommendations (product_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
                "risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate) VALUES ($1, $2, 1.0, 400, 100, $3, 'CRITICAL', false, 'v3.1', 'typed', 50)",
                pid, org_id, rec_qty)
        return pid

    async def call(org_id, fn, *args, **kwargs):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await fn(*args, db=db, **kwargs)

    def user(org_id):
        return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")

    yield SimpleNamespace(org=make_org, product=product, call=call, user=user)


async def test_the_product_page_sets_and_clears_a_unit_cost(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    out = await world.call(org, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(unit_cost=31.5), current_user=world.user(org))
    assert out.unit_cost == 31.5
    out = await world.call(org, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(unit_cost=None), current_user=world.user(org))
    assert out.unit_cost is None


async def test_the_buy_list_puts_a_value_on_each_order_and_never_counts_an_unknown_cost_as_free(world, admin_conn):
    org = await world.org()
    priced = await world.product(org, stock=40, unit_cost=Decimal("31.50"), rec_qty=460, supplier="Acme")
    unpriced = await world.product(org, stock=10, unit_cost=None, rec_qty=200)
    idle = await world.product(org, stock=300, unit_cost=Decimal("2.00"), rec_qty=0)  # no order: off the list, but its stock counts
    await world.product(org, stock=999, unit_cost=Decimal("100.00"), status="watchlist")  # a market idea: not the client's stock
    await admin_conn.execute(  # an open order still on the way
        "INSERT INTO purchase_orders (organization_id, product_id, qty, placed_on, expected_on) VALUES ($1, $2, 100, $3, $4)",
        org, priced, TODAY, TODAY + timedelta(days=20))
    out = await world.call(org, buy_api.get_buy_list, include_all=False, current_user=world.user(org))
    items = {i["product_id"]: i for i in out.items}
    assert set(items) == {str(priced), str(unpriced)}
    p, u = items[str(priced)], items[str(unpriced)]
    assert (p["unit_cost"], p["order_value"], p["stock_value"]) == (31.5, 14490.0, 1260.0)  # 460 and 40 units at 31.50
    assert (u["unit_cost"], u["order_value"], u["stock_value"]) == (None, None, None)
    assert out.currency == "USD"
    assert out.values == {
        "orders": 2, "order_value": 14490.0, "orders_without_cost": 1,
        "stock_value": 1860.0,  # 40 x 31.50 + 300 x 2.00 (the idle product counts; the market idea does not)
        "on_order_value": 3150.0,  # 100 on the way x 31.50
        "stock_without_cost": 1,
    }
    del idle


async def test_values_are_in_the_organizations_currency_and_the_csv_carries_them(world, admin_conn):
    org = await world.org()
    await admin_conn.execute("UPDATE organizations SET currency = 'INR' WHERE id = $1", org)
    await world.product(org, unit_cost=Decimal("420.00"), rec_qty=460)
    await world.product(org, rec_qty=200)
    assert (await world.call(org, buy_api.get_buy_list, include_all=False, current_user=world.user(org))).currency == "INR"
    response = await world.call(org, buy_api.export_buy_list, supplier=None, current_user=world.user(org))
    rows = list(csv.DictReader(io.StringIO(response.body.decode("utf-8").lstrip("﻿"))))
    assert sorted((r["Unit cost"], r["Order value"]) for r in rows) == [("", ""), ("420.00", "193200.00")]
    header = next(csv.reader(io.StringIO(response.body.decode("utf-8").lstrip("﻿"))))
    assert header[:6] == ["Supplier", "SKU", "Product", "Order quantity", "Recommended quantity", "Order by"]  # the first columns stay put


async def test_the_monday_email_reads_the_values_from_the_database(world, admin_conn):
    org = await world.org()
    await world.product(org, stock=40, unit_cost=Decimal("10.00"), rec_qty=460)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        worth = await reports._worth_section(db, org)
    assert worth == {"currency": "USD", "stock_value": 400.0, "on_order_value": 0.0, "stock_without_cost": 0}
