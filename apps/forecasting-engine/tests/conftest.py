"""DB-backed tests: run against a throwaway Postgres with apps/api's
migrations applied (CI service container, or a local *_ci database).
TEST_ADMIN_DATABASE_URL is a superuser DSN used only to seed and clean up;
the code under test connects as app_forecasting (DATABASE_URL), RLS and all.
"""

from __future__ import annotations

import os
import uuid
from datetime import date, timedelta

import asyncpg
import pytest

from app.config import settings

ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


def pytest_configure(config):
    for url in (settings.database_url, ADMIN_DSN):
        name = url.rsplit("/", 1)[-1].split("?", 1)[0]
        if not name.endswith(("_ci", "_test")):
            raise pytest.UsageError(
                f"Refusing to run against database {name or '(unset)'!r}: set DATABASE_URL and "
                "TEST_ADMIN_DATABASE_URL to a throwaway *_ci/*_test database."
            )


@pytest.fixture
async def admin_conn():
    conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def seeded_org(admin_conn):
    """An org with one product, one trend, and 10 weeks of 5 units/day sales."""
    org_id = await admin_conn.fetchval(
        "INSERT INTO organizations (name) VALUES ($1) RETURNING id", f"fc-test-{uuid.uuid4()}"
    )
    product_id = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, sku, source) VALUES ($1, 'Bottle', 'FC-1', 'manual') RETURNING id",
        org_id,
    )
    trend_id = await admin_conn.fetchval("INSERT INTO trends (name) VALUES ('fc test trend') RETURNING id")
    start = date.today() - timedelta(weeks=10)
    await admin_conn.executemany(
        "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source) "
        "VALUES ($1, $2, 'FC-1', $3, 5, 'csv_upload')",
        [(org_id, product_id, start + timedelta(days=d)) for d in range(71)],
    )
    yield {"org_id": org_id, "product_id": product_id, "trend_id": trend_id}
    for table in ("forecast_outcomes", "demand_signal_snapshots", "product_demand_signals", "sales_history", "products"):
        await admin_conn.execute(f"DELETE FROM {table} WHERE organization_id = $1", org_id)
    await admin_conn.execute("DELETE FROM trends WHERE id = $1", trend_id)
    await admin_conn.execute("DELETE FROM organizations WHERE id = $1", org_id)
