"""Orders on the way (migration 0086): marking an order placed stops the Buy List asking for it again.

Until 2026-10-25 a quantity was worked out from stock on hand alone, so the week after an order was placed the list asked
for the same order again until the stock figure was updated. Now open orders count toward the stock position until they
arrive, and the recommendation is recomputed the moment an order is placed, received or cancelled."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.auth.dependencies import CurrentUser
from app.auth.session import issue_app_token
from app.db import fresh_worker_session, set_tenant
from app.outcomes import needed_units
from app.purchase_orders import counted_on_order, order_state
from app.routers import forecasting as buy_api
from app.routers import purchase_orders as po_api
from app.tasks.purchase_recommendation import _compute_org, _compute_recommendation

TODAY = datetime.now(timezone.utc).date()


# --- the pure parts -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("expected,stock_as_of,today,state", [
    (date(2026, 11, 2), None, date(2026, 10, 25), "on_the_way"),
    (date(2026, 10, 20), None, date(2026, 10, 25), "late"),  # late, no count since: presumably still coming
    (date(2026, 10, 20), datetime(2026, 10, 19, 23, tzinfo=timezone.utc), date(2026, 10, 25), "late"),  # the count is older than the delivery
    (date(2026, 10, 20), datetime(2026, 10, 20, 0, 15, tzinfo=timezone.utc), date(2026, 10, 25), "in_stock_count"),  # counted on the day: included
    (date(2026, 11, 2), datetime(2026, 11, 3, tzinfo=timezone.utc), date(2026, 10, 25), "in_stock_count"),
])
def test_whether_an_order_still_counts_as_on_the_way(expected, stock_as_of, today, state):
    assert order_state(expected, stock_as_of, today) == state


def test_only_open_orders_not_yet_in_a_stock_count_are_counted():
    o = lambda qty, expected, status="open": SimpleNamespace(qty=qty, expected_on=expected, status=status)  # noqa: E731
    orders = [o(100, date(2026, 11, 2)), o(50, date(2026, 10, 20)), o(70, date(2026, 11, 2), "received"), o(30, date(2026, 11, 2), "cancelled")]
    assert counted_on_order(orders, None, date(2026, 10, 25)) == 150
    assert counted_on_order(orders, datetime(2026, 10, 21, tzinfo=timezone.utc), date(2026, 10, 25)) == 100  # the Oct 20 one is in that count


def test_the_quantity_and_the_risk_work_from_stock_plus_orders_on_the_way():
    inv = SimpleNamespace(current_stock=40, avg_weekly_sell_through=50, lead_time_days=28, safety_stock_days=14, moq=10)
    alone = _compute_recommendation(inv, 1.0, 8, 1.15)
    with_order = _compute_recommendation(inv, 1.0, 8, 1.15, on_order=300)
    # 8 weeks x 50 + 100 safety - 40 = 460; with 300 on the way, 160
    assert (alone["recommended_qty"], alone["risk_level"], alone["on_order"]) == (460, "CRITICAL", 0)
    assert (with_order["recommended_qty"], with_order["risk_level"], with_order["on_order"]) == (160, "OK", 300)


def test_what_was_needed_leaves_out_what_was_already_on_the_way():
    assert needed_units(sold=400, safety_stock=100, stock_at_decision=40) == 460
    assert needed_units(sold=400, safety_stock=100, stock_at_decision=40, on_order=300) == 160
    assert needed_units(sold=100, safety_stock=0, stock_at_decision=40, on_order=300) == 0


# --- against the database -------------------------------------------------------------------------------------


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, stock=40, stock_source="csv", stock_as_of=None, status="active", supplier="Acme"):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', $3) RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}", status)
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq, "
            "supplier, stock_source, stock_as_of) VALUES ($1, $2, $3, 50, 28, 14, 10, $4, $5, $6)",
            pid, org_id, stock, supplier, stock_source, stock_as_of or datetime.now(timezone.utc) - timedelta(days=1))
        return pid

    async def user(org_id, role="client_admin"):
        uid = await admin_conn.fetchval(
            "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
            org_id, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
        return CurrentUser(user_id=uid, organization_id=org_id, role=role)

    async def run(org_id):
        params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE active = true"))
        await _compute_org(str(org_id), "test", params, None)

    async def rec(pid):
        return await admin_conn.fetchrow("SELECT recommended_qty, on_order, risk_level FROM purchase_recommendations WHERE product_id = $1", pid)

    async def call(org_id, fn, *args, **kwargs):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            return await fn(*args, db=db, **kwargs)

    yield SimpleNamespace(org=make_org, product=product, user=user, run=run, rec=rec, call=call)


async def test_marking_an_order_placed_counts_it_at_once_and_the_list_stops_asking(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    me = await world.user(org)
    await world.run(org)
    assert (await world.rec(pid))["recommended_qty"] == 460
    out = await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=300), current_user=me)
    assert (out.qty, out.status, out.state, out.counted) == (300, "open", "on_the_way", True)
    assert (out.placed_on, out.expected_on, out.supplier, out.recommended_qty) == (TODAY, TODAY + timedelta(days=28), "Acme", 460)  # defaults
    rec = await world.rec(pid)  # recomputed at once, not at the next 2-hourly run
    assert (rec["recommended_qty"], rec["on_order"]) == (160, 300)
    item = (await world.call(org, buy_api.get_buy_list, include_all=True, current_user=me)).items[0]
    assert (item["on_hand"], item["on_order"], item["order_qty"]) == (40, 300, 160)
    assert item["weeks_of_cover"] == pytest.approx(round(340 / 50, 1))  # cover counts what is on the way


async def test_an_order_that_covers_everything_takes_the_product_off_the_list(world):
    org = await world.org()
    pid = await world.product(org)
    me = await world.user(org)
    await world.run(org)
    await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=460), current_user=me)
    assert (await world.call(org, buy_api.get_buy_list, include_all=False, current_user=me)).items == []
    assert (await world.call(org, po_api.list_orders, include_closed=False, current_user=me))[0].qty == 460  # it is listed as on order


async def test_receiving_adds_the_units_to_a_typed_stock_figure_and_the_order_stops_counting(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock_source="csv")
    me = await world.user(org)
    await world.run(org)
    placed = await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=300), current_user=me)
    out = await world.call(org, po_api.receive_order, placed.id, po_api.ReceiveIn(), current_user=me)
    assert (out.status, out.received_on, out.state, out.counted) == ("received", TODAY, None, False)
    inv = await admin_conn.fetchrow("SELECT current_stock, stock_source FROM product_inventory WHERE product_id = $1", pid)
    assert (inv["current_stock"], inv["stock_source"]) == (340, "manual")
    assert await admin_conn.fetchval("SELECT on_hand FROM inventory_snapshots WHERE product_id = $1", pid) == 340
    rec = await world.rec(pid)
    assert (rec["recommended_qty"], rec["on_order"]) == (160, 0)  # the same need, now from stock on hand
    with pytest.raises(HTTPException) as err:
        await world.call(org, po_api.receive_order, placed.id, po_api.ReceiveIn(), current_user=me)
    assert err.value.status_code == 409


@pytest.mark.parametrize("case", ["shopify", "newer_count", "told_not_to"])
async def test_receiving_leaves_the_stock_alone_when_it_already_includes_the_delivery(world, admin_conn, case):
    org = await world.org()
    pid = await world.product(org, stock_source="shopify" if case == "shopify" else "csv")
    me = await world.user(org)
    placed = await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=300, expected_on=TODAY), current_user=me)
    if case == "newer_count":  # a count taken on the delivery day should already hold the order
        await admin_conn.execute("UPDATE product_inventory SET stock_as_of = now() WHERE product_id = $1", pid)
    payload = po_api.ReceiveIn(add_to_stock=False) if case == "told_not_to" else po_api.ReceiveIn()
    await world.call(org, po_api.receive_order, placed.id, payload, current_user=me)
    assert await admin_conn.fetchval("SELECT current_stock FROM product_inventory WHERE product_id = $1", pid) == 40


async def test_cancelling_puts_the_full_quantity_back_on_the_list(world):
    org = await world.org()
    pid = await world.product(org)
    me = await world.user(org)
    await world.run(org)
    placed = await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=300), current_user=me)
    out = await world.call(org, po_api.cancel_order, placed.id, current_user=me)
    assert out.status == "cancelled"
    assert tuple(await world.rec(pid)) == (460, 0, "CRITICAL")


async def test_an_order_already_in_a_newer_stock_count_is_not_counted_twice_by_the_job(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, stock_as_of=datetime.now(timezone.utc))  # counted today
    me = await world.user(org)
    await admin_conn.execute(  # due last week: today's count should include it
        "INSERT INTO purchase_orders (organization_id, product_id, qty, placed_on, expected_on) VALUES ($1, $2, 300, $3, $4)",
        org, pid, TODAY - timedelta(days=30), TODAY - timedelta(days=7))
    await world.run(org)
    assert tuple(await world.rec(pid))[:2] == (460, 0)
    listed = (await world.call(org, po_api.list_orders, include_closed=False, current_user=me))[0]
    assert (listed.state, listed.counted) == ("in_stock_count", False)


async def test_orders_are_checked_on_the_way_in(world):
    org = await world.org()
    pid = await world.product(org)
    idea = await world.product(org, status="watchlist")
    me = await world.user(org)
    with pytest.raises(HTTPException) as err:
        await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=10, expected_on=TODAY - timedelta(days=1)), current_user=me)
    assert err.value.status_code == 422
    with pytest.raises(HTTPException) as err:
        await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=10, expected_on=TODAY + timedelta(days=800)), current_user=me)
    assert err.value.status_code == 422
    with pytest.raises(HTTPException) as err:
        await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=idea, qty=10), current_user=me)
    assert err.value.status_code == 404  # a market idea is not the client's product
    placed = await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=10), current_user=me)
    with pytest.raises(HTTPException) as err:
        await world.call(org, po_api.receive_order, placed.id, po_api.ReceiveIn(received_on=TODAY + timedelta(days=1)), current_user=me)
    assert err.value.status_code == 422


async def test_one_client_never_sees_or_orders_against_anothers_products(world):
    org_a, org_b = await world.org(), await world.org()
    pid = await world.product(org_a)
    a, b = await world.user(org_a), await world.user(org_b)
    placed = await world.call(org_a, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=10), current_user=a)
    assert await world.call(org_b, po_api.list_orders, include_closed=True, current_user=b) == []
    with pytest.raises(HTTPException) as err:
        await world.call(org_b, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=10), current_user=b)
    assert err.value.status_code == 404
    with pytest.raises(HTTPException) as err:
        await world.call(org_b, po_api.cancel_order, placed.id, current_user=b)
    assert err.value.status_code == 404


async def test_a_changed_quantity_stops_applying_once_an_order_is_placed(world):
    org = await world.org()
    pid = await world.product(org)
    me = await world.user(org)
    await world.run(org)
    await world.call(org, buy_api.set_override, pid, buy_api.OverrideIn(qty=600, reason="Supplier minimum"), current_user=me)
    assert (await world.call(org, buy_api.get_buy_list, include_all=True, current_user=me)).items[0]["order_qty"] == 600
    await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=600), current_user=me)
    item = (await world.call(org, buy_api.get_buy_list, include_all=True, current_user=me)).items[0]
    assert (item["override"], item["order_qty"]) == (None, 0)  # 600 on the way covers the 460 needed


async def test_the_monday_snapshot_keeps_what_was_on_the_way(world, admin_conn):
    from app.outcome_ledger import save_recommendation_snapshots

    org = await world.org()
    pid = await world.product(org)
    me = await world.user(org)
    await world.run(org)
    await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=300), current_user=me)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await save_recommendation_snapshots(db, org, TODAY)
        await db.commit()
    snap = await admin_conn.fetchrow("SELECT recommended_qty, stock_at_decision, on_order FROM purchase_recommendation_snapshots WHERE product_id = $1", pid)
    assert tuple(snap) == (160, 40, 300)


async def test_a_viewer_can_see_orders_but_not_place_receive_or_cancel_them(world, asgi_app):
    org = await world.org()
    pid = await world.product(org)
    viewer = issue_app_token((await world.user(org, "viewer")).user_id, org, "viewer")
    editor = issue_app_token((await world.user(org, "client_manager")).user_id, org, "client_manager")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
        body = {"product_id": str(pid), "qty": 50}
        assert (await client.post("/purchase-orders", json=body, headers=h(viewer))).status_code == 403
        created = await client.post("/purchase-orders", json=body, headers=h(editor))
        assert created.status_code == 201
        assert (await client.get("/purchase-orders", headers=h(viewer))).json()[0]["qty"] == 50
        order_id = created.json()["id"]
        assert (await client.post(f"/purchase-orders/{order_id}/receive", json={}, headers=h(viewer))).status_code == 403
        assert (await client.post(f"/purchase-orders/{order_id}/cancel", headers=h(viewer))).status_code == 403
        assert (await client.post(f"/purchase-orders/{order_id}/receive", json={}, headers=h(editor))).status_code == 200


async def test_recomputing_one_product_leaves_the_others_alone(world, admin_conn):
    org = await world.org()
    ordered, other = await world.product(org), await world.product(org)
    me = await world.user(org)
    await world.run(org)
    await admin_conn.execute("UPDATE product_inventory SET current_stock = 0 WHERE product_id = $1", other)  # changed, not yet recomputed
    await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=ordered, qty=300), current_user=me)
    assert tuple(await world.rec(other))[:2] == (460, 0)  # still there, still the 2-hourly run's number


async def test_a_suppliers_open_orders_export_as_a_spreadsheet_and_a_pdf(world, admin_conn, asgi_app):
    org = await world.org()
    acme, bata, called_off = await world.product(org), await world.product(org, supplier="Bata"), await world.product(org)
    await admin_conn.execute("UPDATE product_inventory SET unit_cost = 2.50 WHERE product_id = $1", acme)
    me = await world.user(org)
    for pid in (acme, bata, called_off):
        await world.call(org, po_api.create_order, po_api.PurchaseOrderIn(product_id=pid, qty=100), current_user=me)
    cancelled = (await world.call(org, po_api.list_orders, include_closed=False, current_user=me))[-1]
    await world.call(org, po_api.cancel_order, cancelled.id, current_user=me)  # closed orders are never exported
    viewer = issue_app_token((await world.user(org, "viewer")).user_id, org, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        h = {"Authorization": f"Bearer {viewer}"}  # anyone who can see the orders can send them
        sheet = await client.get("/purchase-orders/export.csv", params={"supplier": "acme"}, headers=h)
        assert sheet.status_code == 200 and sheet.headers["content-type"].startswith("text/csv")
        assert f'filename="purchase-orders-acme-{TODAY.isoformat()}.csv"' in sheet.headers["content-disposition"]
        rows = sheet.text.lstrip("﻿").splitlines()
        expected_by = (TODAY + timedelta(days=28)).isoformat()
        assert len(rows) == 2 and rows[1].startswith("Acme,") and rows[1].endswith(f",100,{TODAY.isoformat()},{expected_by},2.50,250.00")
        pdf = await client.get("/purchase-orders/export.pdf", headers=h)
        assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF-") and pdf.content.count(b"/Type /Page\n") == 2  # Acme and Bata
        assert (await client.get("/purchase-orders/export.csv", params={"supplier": "Nobody"}, headers=h)).status_code == 404


async def test_one_client_never_exports_anothers_orders(world):
    mine, theirs = await world.org(), await world.org()
    me, them = await world.user(mine), await world.user(theirs)
    await world.call(theirs, po_api.create_order, po_api.PurchaseOrderIn(product_id=await world.product(theirs), qty=50), current_user=them)
    with pytest.raises(HTTPException) as err:
        await world.call(mine, po_api.export_orders_csv, supplier=None, current_user=me)
    assert err.value.status_code == 404
