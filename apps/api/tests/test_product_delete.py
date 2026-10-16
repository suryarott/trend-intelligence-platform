"""Deleting products (DELETE /products/{id}, DELETE /products, migration 0081): a product with data attached can be deleted, its derived
data goes with it, the client's uploaded sales rows stay (unlinked), the whole-catalogue delete keeps market ideas, and nothing of another
client is touched."""

import json
import uuid

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers import products as products_router


async def product(admin_conn, org, name, status="active"):
    return await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, 'manual', $3, $4::jsonb) RETURNING id",
                                     org, name, status, json.dumps({"search_query": [name.lower()]}))


async def with_data(admin_conn, org, pid):
    """The kinds of rows that used to block a delete."""
    await admin_conn.execute("INSERT INTO product_inventory (product_id, organization_id) VALUES ($1, $2)", pid, org)
    await admin_conn.execute("INSERT INTO product_demand_signals (product_id, organization_id, demand_signal, signal_level, forecast_rules_version) "
                             "VALUES ($1, $2, 1.2, 'HIGH', 'v1')", pid, org)
    await admin_conn.execute("INSERT INTO product_enrichments (product_id, organization_id, search_keyword, status) VALUES ($1, $2, 'dog bed', 'done')", pid, org)
    await admin_conn.execute("INSERT INTO sales_history (organization_id, product_id, sale_date, units_sold) VALUES ($1, $2, current_date, 3)", org, pid)


async def call(org, fn, *args):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        return await fn(*args, CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db)


@pytest.fixture(autouse=True)
def no_rebuild(monkeypatch):
    monkeypatch.setattr(products_router, "_trigger_client_graph_rebuild", lambda org: None)


async def test_a_product_with_data_attached_is_deleted_and_its_sales_rows_are_kept_unlinked(admin_conn, make_org):
    org = await make_org()
    pid = await product(admin_conn, org, "Dog Bed")
    await with_data(admin_conn, org, pid)
    await call(org, products_router.delete_product, pid)
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE id = $1", pid) == 0
    for table in ("product_inventory", "product_demand_signals", "product_enrichments"):
        assert await admin_conn.fetchval(f"SELECT count(*) FROM {table} WHERE product_id = $1", pid) == 0, table
    assert await admin_conn.fetchval("SELECT count(*) FROM sales_history WHERE organization_id = $1 AND product_id IS NULL", org) == 1


async def test_deleting_the_catalogue_keeps_market_ideas_and_never_touches_another_client(admin_conn, make_org):
    org, other = await make_org(), await make_org()
    mine = [await product(admin_conn, org, n) for n in ("Dog Bed", "Cat Tree")]
    await with_data(admin_conn, org, mine[0])
    idea = await product(admin_conn, org, "Air Fryer", status="watchlist")
    theirs = await product(admin_conn, other, "Their Bed")
    out = await call(org, products_router.delete_catalog)
    assert out.deleted == 2
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE id = ANY($1)", mine) == 0
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE id = $1", idea) == 1  # a market idea is not catalogue
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE id = $1", theirs) == 1
    assert (await call(org, products_router.delete_catalog)).deleted == 0  # nothing left to delete
