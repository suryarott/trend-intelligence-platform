"""BR-009 at the database layer: the RLS policies themselves, exercised
through the same app_user role the API runs as — independent of any
route-level check, so a route that forgets to filter by organization still
can't leak another tenant's rows."""

import uuid

import asyncpg
import pytest
from sqlalchemy import select, text

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.models import Product


async def _seed_products(admin_conn, org_a, org_b):
    await admin_conn.execute("INSERT INTO products (organization_id, name, source) VALUES ($1, 'A widget', 'manual')", org_a)
    await admin_conn.execute("INSERT INTO products (organization_id, name, source) VALUES ($1, 'B widget', 'manual')", org_b)


async def test_tenant_sees_only_its_own_rows(admin_conn, make_org):
    org_a, org_b = await make_org(), await make_org()
    await _seed_products(admin_conn, org_a, org_b)

    async with fresh_worker_session() as db:
        await set_tenant(db, org_a)
        names = (await db.execute(select(Product.name).where(Product.organization_id.in_([org_a, org_b])))).scalars().all()
    assert names == ["A widget"]


async def test_no_tenant_set_sees_nothing(admin_conn, make_org):
    org_a, org_b = await make_org(), await make_org()
    await _seed_products(admin_conn, org_a, org_b)

    async with fresh_worker_session() as db:
        rows = (await db.execute(select(Product).where(Product.organization_id.in_([org_a, org_b])))).scalars().all()
    assert rows == []


async def test_cannot_write_into_another_tenant(make_org):
    org_a, org_b = await make_org(), await make_org()
    async with fresh_worker_session() as db:
        await set_tenant(db, org_a)
        with pytest.raises(Exception, match="row-level security"):
            await db.execute(
                text("INSERT INTO products (organization_id, name, source) VALUES (:org, 'smuggled', 'manual')"),
                {"org": org_b},
            )
            await db.flush()


async def test_forecasting_tables_are_tenant_scoped(admin_conn, make_org, make_trend):
    """Migration 0036's new table carries the same policy as the rest."""
    org_a, org_b = await make_org(), await make_org()
    trend_id = await make_trend()
    for org in (org_a, org_b):
        product_id = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, source) VALUES ($1, 'p', 'manual') RETURNING id", org
        )
        await admin_conn.execute(
            "INSERT INTO demand_signal_snapshots (organization_id, product_id, trend_id, demand_signal, "
            "forecast_rules_version, snapshot_date) VALUES ($1, $2, $3, 50, 'v1', current_date)",
            org, product_id, trend_id,
        )
    conn = await asyncpg.connect(settings.database_url.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        async with conn.transaction():
            await conn.execute(f"SET LOCAL app.current_org = '{uuid.UUID(str(org_a))}'")
            orgs = await conn.fetch(
                "SELECT organization_id FROM demand_signal_snapshots WHERE organization_id = ANY($1::uuid[])", [org_a, org_b]
            )
    finally:
        await conn.close()
    assert [r["organization_id"] for r in orgs] == [org_a]


async def test_platform_admin_role_reads_across_tenants_but_cannot_write(admin_conn, make_org):
    org_a, org_b = await make_org(), await make_org()
    await _seed_products(admin_conn, org_a, org_b)
    conn = await asyncpg.connect(settings.database_url_platform_admin.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        count = await conn.fetchval("SELECT count(*) FROM products WHERE organization_id = ANY($1::uuid[])", [org_a, org_b])
        assert count == 2
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("DELETE FROM products WHERE organization_id = $1", org_a)
    finally:
        await conn.close()
