"""Stock counts carry when they were taken and where they came from (migration 0085, app/stock.py).

Until 2026-10-25 current_stock was a number typed once with no date, and every restock quantity rested on it however old
it was. Now every count (catalogue upload, product page, Shopify) is dated, kept in inventory_snapshots, and the Buy List
says how old it is."""

import csv
import io
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import forecasting as buy_api
from app.routers import products as products_api
from app.stock import STALE_AFTER_DAYS, clear_stock, record_stock, stock_age_days
from app.tasks.catalog import save_inventory


# --- the pure parts -------------------------------------------------------------------------------------------


def _inv():
    return SimpleNamespace(organization_id=uuid.uuid4(), product_id=uuid.uuid4(), current_stock=5, stock_as_of=None, stock_source=None)


def test_a_count_sets_the_stock_with_its_date_and_source_and_is_kept_as_reported():
    inv, when = _inv(), datetime(2026, 10, 20, 9, tzinfo=timezone.utc)
    snap = record_stock(inv, -3, "shopify", when)  # an oversold Shopify variant
    assert (inv.current_stock, inv.stock_as_of, inv.stock_source) == (0, when, "shopify")
    assert (snap.on_hand, snap.source, snap.as_of, snap.product_id, snap.organization_id) == (-3, "shopify", when, inv.product_id, inv.organization_id)


def test_an_unknown_source_is_refused_and_clearing_removes_the_date():
    inv = _inv()
    with pytest.raises(ValueError):
        record_stock(inv, 10, "guess")
    record_stock(inv, 10, "manual")
    clear_stock(inv)
    assert (inv.current_stock, inv.stock_as_of, inv.stock_source) == (None, None, None)


@pytest.mark.parametrize("as_of,expected", [
    (None, None),
    (datetime(2026, 10, 25, 23, 0, tzinfo=timezone.utc), 0),
    (datetime(2026, 10, 24, 0, 1, tzinfo=timezone.utc), 1),
    (datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc), 10),
    (datetime(2026, 10, 27, 0, 0, tzinfo=timezone.utc), 0),  # a clock a little ahead never gives a negative age
])
def test_the_age_of_a_count_in_whole_days(as_of, expected):
    assert stock_age_days(as_of, date(2026, 10, 25)) == expected


# --- against the database -------------------------------------------------------------------------------------


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, stock=40, as_of=None, source=None, rec_qty=None):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq, stock_as_of, stock_source) "
            "VALUES ($1, $2, $3, 50, 28, 14, 10, $4, $5)", pid, org_id, stock, as_of, source)
        if rec_qty is not None:
            await admin_conn.execute(
                "INSERT INTO purchase_recommendations (product_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
                "risk_level, trend_driven, scoring_rules_version, rate_source, weekly_rate) VALUES ($1, $2, 1.0, 400, 100, $3, 'CRITICAL', false, 'v3', 'typed', 50)",
                pid, org_id, rec_qty)
        return pid

    async def call(org_id, fn, *args, **kwargs):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await fn(*args, db=db, **kwargs)

    async def snapshots(pid):
        return [dict(r) for r in await admin_conn.fetch("SELECT on_hand, source, as_of FROM inventory_snapshots WHERE product_id = $1 ORDER BY created_at", pid)]

    def user(org_id):
        return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")

    yield SimpleNamespace(org=make_org, product=product, call=call, snapshots=snapshots, user=user)


async def test_typing_a_stock_figure_on_the_product_page_dates_it_and_keeps_the_count(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, as_of=datetime.now(timezone.utc) - timedelta(days=30), source="csv")
    out = await world.call(org, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(current_stock=120), current_user=world.user(org))
    assert out.current_stock == 120 and out.stock_source == "manual" and (datetime.now(timezone.utc) - out.stock_as_of) < timedelta(minutes=1)
    assert [(s["on_hand"], s["source"]) for s in await world.snapshots(pid)] == [(120, "manual")]


async def test_editing_other_fields_leaves_the_stock_date_alone_and_blanking_the_stock_clears_it(world, admin_conn):
    org = await world.org()
    counted = datetime.now(timezone.utc) - timedelta(days=3)
    pid = await world.product(org, as_of=counted, source="csv")
    out = await world.call(org, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(supplier="Acme"), current_user=world.user(org))
    assert out.stock_as_of == counted and out.stock_source == "csv" and await world.snapshots(pid) == []  # a supplier edit is not a count
    out = await world.call(org, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(current_stock=None), current_user=world.user(org))
    assert (out.current_stock, out.stock_as_of, out.stock_source) == (None, None, None)


async def test_a_catalogue_upload_dates_its_counts_as_from_the_file(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await save_inventory(db, pid, org, {"current_stock": 75, "lead_time_days": 21})
        await db.commit()
    row = await admin_conn.fetchrow("SELECT current_stock, lead_time_days, stock_source, stock_as_of FROM product_inventory WHERE product_id = $1", pid)
    assert (row["current_stock"], row["lead_time_days"], row["stock_source"]) == (75, 21, "csv") and row["stock_as_of"] is not None
    assert [(s["on_hand"], s["source"]) for s in await world.snapshots(pid)] == [(75, "csv")]


async def test_snapshots_can_be_added_and_read_but_never_changed_or_deleted_by_the_app(world):
    org = await world.org()
    pid = await world.product(org)
    await world.call(org, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(current_stock=10), current_user=world.user(org))
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        assert (await db.execute(text("SELECT count(*) FROM inventory_snapshots"))).scalar() == 1
    for statement in ("UPDATE inventory_snapshots SET on_hand = 0", "DELETE FROM inventory_snapshots"):
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            with pytest.raises(Exception, match="permission denied"):
                await db.execute(text(statement))


async def test_one_client_never_sees_anothers_counts(world):
    org_a, org_b = await world.org(), await world.org()
    pid = await world.product(org_a)
    await world.call(org_a, products_api.update_product_inventory, pid, products_api.ProductInventoryUpdateRequest(current_stock=10), current_user=world.user(org_a))
    async with fresh_worker_session() as db:
        await set_tenant(db, org_b)
        assert (await db.execute(text("SELECT count(*) FROM inventory_snapshots"))).scalar() == 0


async def test_the_buy_list_says_how_old_each_count_is_and_flags_old_ones(world):
    org = await world.org()
    now = datetime.now(timezone.utc)
    fresh = await world.product(org, as_of=now - timedelta(hours=2), source="shopify", rec_qty=300)
    old = await world.product(org, as_of=now - timedelta(days=STALE_AFTER_DAYS + 2), source="csv", rec_qty=300)
    edge = await world.product(org, as_of=now - timedelta(days=STALE_AFTER_DAYS), source="manual", rec_qty=300)
    undated = await world.product(org, rec_qty=300)  # a count from before counts were dated, with no date at all
    items = {i["product_id"]: i for i in (await world.call(org, buy_api.get_buy_list, include_all=True, current_user=world.user(org))).items}
    assert (items[str(fresh)]["stock_source"], items[str(fresh)]["stock_age_days"], items[str(fresh)]["stock_stale"]) in {("shopify", 0, False), ("shopify", 1, False)}
    assert (items[str(old)]["stock_age_days"], items[str(old)]["stock_stale"]) == (STALE_AFTER_DAYS + 2, True)
    assert items[str(edge)]["stock_stale"] is False  # a week old is still this week's count
    assert (items[str(undated)]["stock_as_of"], items[str(undated)]["stock_age_days"], items[str(undated)]["stock_stale"]) == (None, None, True)
    response = await world.call(org, buy_api.export_buy_list, supplier=None, current_user=world.user(org))
    rows = list(csv.DictReader(io.StringIO(response.body.decode("utf-8").lstrip("﻿"))))
    by_old = {r["Stock counted on"] for r in rows}
    assert (now - timedelta(days=STALE_AFTER_DAYS + 2)).date().isoformat() in by_old and "" in by_old
