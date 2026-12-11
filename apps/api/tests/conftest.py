"""Shared fixtures for the API test suite.

These tests run against a REAL Postgres (pgvector) with every migration
applied from an empty database — in CI a throwaway service container, and
locally a separate database (see tests/README.md). They write and delete
rows, so the suite refuses to start unless every configured database's
name ends in `_ci` or `_test`: pointing it at the dev or production
database by mistake must fail loudly, not delete data.
"""

from __future__ import annotations

import uuid

import asyncpg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings

_SAFE_SUFFIXES = ("_ci", "_test")

# The analysis a catalog upload starts (app/pipeline.py) calls the engines and paid APIs: off for every test but its own.
settings.onboarding_pipeline_enabled = False
# The LLM daily call limit counts in Redis (app/llm.py), which CI does not run: off for every test but its own.
settings.llm_daily_call_limit = 0


def _db_name(url: str) -> str:
    return url.rsplit("/", 1)[-1].split("?", 1)[0]


def pytest_configure(config):
    for url in (settings.database_url, settings.database_url_admin, settings.database_url_platform_admin):
        name = _db_name(url)
        if not name.endswith(_SAFE_SUFFIXES):
            raise pytest.UsageError(
                f"Refusing to run: database '{name}' doesn't end in {_SAFE_SUFFIXES}. These tests write and "
                "delete rows — point DATABASE_URL, DATABASE_URL_ADMIN and DATABASE_URL_PLATFORM_ADMIN at a "
                "throwaway database (tests/README.md)."
            )


def _plain(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://")


@pytest.fixture
async def admin_conn():
    """Superuser connection — bypasses RLS, for seeding and cleanup only."""
    conn = await asyncpg.connect(_plain(settings.database_url_admin))
    try:
        yield conn
    finally:
        await conn.close()


@pytest.fixture
async def admin_db():
    """An app_admin (BYPASSRLS, SELECT-only) session on its own engine —
    app.db's module-level admin pool binds to the first event loop that
    uses it, and every test gets a new loop."""
    engine = create_async_engine(settings.database_url_platform_admin)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False, autoflush=False)() as session:
            yield session
    finally:
        await engine.dispose()


@pytest.fixture
async def make_org(admin_conn):
    """Creates organizations and deletes them (and their tenant rows)
    afterwards, even if the test fails."""
    created: list[uuid.UUID] = []

    async def _make(name: str | None = None) -> uuid.UUID:
        org_id = await admin_conn.fetchval(
            "INSERT INTO organizations (name) VALUES ($1) RETURNING id", name or f"test-org-{uuid.uuid4()}"
        )
        created.append(org_id)
        return org_id

    yield _make
    for org_id in created:
        for table in ("onboarding_runs", "alert_history", "alert_rules", "opportunities", "trend_relevance_scores", "forecast_outcomes", "demand_signal_snapshots", "product_demand_signals", "sales_history",
                      "shopify_connections", "catalog_uploads", "sales_uploads", "product_enrichments",
                      "product_inventory", "purchase_recommendations", "research_reports", "trend_product_mapping",
                      "product_price_tracking", "product_stockouts", "purchase_recommendation_outcomes", "purchase_recommendation_snapshots",
                      "forecast_week_outcomes", "product_forecasts", "purchase_overrides", "stockout_dismissals", "demand_events", "price_events", "generated_reports", "scheduled_reports", "digest_destinations", "inventory_snapshots", "purchase_orders", "scrape_jobs", "knowledge_chunks", "ask_logs", "products"):
            await admin_conn.execute(f"DELETE FROM {table} WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM users WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM organizations WHERE id = $1", org_id)


@pytest.fixture
async def make_trend(admin_conn):
    created: list[uuid.UUID] = []

    async def _make(name: str | None = None, **columns) -> uuid.UUID:
        cols = {"name": name or f"test-trend-{uuid.uuid4()}", **columns}
        keys = ", ".join(cols)
        params = ", ".join(f"${i}" for i in range(1, len(cols) + 1))
        trend_id = await admin_conn.fetchval(f"INSERT INTO trends ({keys}) VALUES ({params}) RETURNING id", *cols.values())
        created.append(trend_id)
        return trend_id

    yield _make
    for trend_id in created:
        # Tenant rows pointing at this trend may outlive make_org's own
        # cleanup (fixture teardown order), so clear them here first.
        await admin_conn.execute(
            "DELETE FROM alert_history WHERE opportunity_id IN (SELECT id FROM opportunities WHERE trend_id = $1)", trend_id)
        await admin_conn.execute(
            "DELETE FROM forecast_outcomes WHERE demand_signal_snapshot_id IN "
            "(SELECT id FROM demand_signal_snapshots WHERE trend_id = $1)", trend_id)
        for table in ("opportunities", "trend_relevance_scores", "demand_signal_snapshots", "product_demand_signals",
                      "trend_lifecycle_events", "trend_metrics", "trend_aliases", "trend_product_mapping", "purchase_recommendations"):
            await admin_conn.execute(f"DELETE FROM {table} WHERE trend_id = $1", trend_id)
        await admin_conn.execute("UPDATE raw_signals SET trend_id = NULL WHERE trend_id = $1", trend_id)
        await admin_conn.execute("DELETE FROM trends WHERE id = $1", trend_id)


@pytest.fixture
async def asgi_app():
    """The FastAPI app for tests that call it over ASGI. Its module-level database engine
    binds its pool to the first test's event loop, and every test runs in its own loop,
    so the pool is thrown away after each such test. The platform-admin pool too: a route using
    get_admin_db (Admin -> Stores) otherwise leaves it on a dead loop, and the next admin route fails."""
    from app.db import admin_engine, engine
    from app.main import app

    yield app
    await engine.dispose()
    await admin_engine.dispose()

