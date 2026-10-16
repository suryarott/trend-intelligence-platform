"""Deliberately thin — Core table definitions mirroring apps/api's
migration 0024 exactly, not the main app's full ORM. Same reasoning as
apps/ingestion-engine/app/db.py: this service and apps/api already agree
on the schema through the migration itself as the single source of truth,
so importing apps/api's whole SQLAlchemy ORM (tenant tables, RLS-aware
session helpers, none of which apply cleanly to a separate role/process)
would be a real coupling cost for no real benefit.

Read-only tables (trends, trend_metrics, trend_relevance_scores,
opportunities, trend_product_mapping, products, forecast_rules,
sales_history) are declared here now even though Sprint 11 has no job
logic that reads them yet — the app_forecasting role already has
SELECT-only grants on all of them (migration 0024), and Sprint 12's
category-popularity/Demand-Signal jobs are the very next thing built on
top of this scaffold.

`set_tenant()` is a deliberate near-duplicate of apps/api's
app/db.py::set_tenant, not an import of it (same no-coupling reasoning
above) — every write to product_demand_signals/forecast_outcomes must
call this per-org first: app_forecasting has no BYPASSRLS (migration
0024's own docstring), so a write without it fails RLS silently-as-zero-
rows-matched, not loudly.
"""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Table,
    Text,
    TIMESTAMP,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings

metadata = MetaData()

# --- writes (app_forecasting has INSERT+SELECT) -----------------------------

product_demand_signals = Table(
    "product_demand_signals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("product_id", UUID(as_uuid=True), ForeignKey("products.id"), nullable=False),
    Column("trend_id", UUID(as_uuid=True), ForeignKey("trends.id"), nullable=True),
    Column("organization_id", UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False),
    Column("demand_signal", Numeric, nullable=False),
    Column("signal_level", String, nullable=False),
    Column("opportunity_contribution", Numeric, nullable=True),
    Column("search_volume_contribution", Numeric, nullable=True),
    Column("category_contribution", Numeric, nullable=True),
    Column("lifecycle_contribution", Numeric, nullable=True),
    Column("confidence", Numeric, nullable=True),
    Column("forecast_rules_version", String, nullable=False),
    Column("computed_at", TIMESTAMP(timezone=True), server_default=func.now()),
)

category_demand_signals = Table(
    "category_demand_signals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("category", String, nullable=False),
    Column("popularity_score", Numeric, nullable=True),
    Column("trend_velocity_contribution", Numeric, nullable=True),
    Column("search_volume_contribution", Numeric, nullable=True),
    Column("computed_at", TIMESTAMP(timezone=True), server_default=func.now()),
)

forecast_outcomes = Table(
    "forecast_outcomes",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("organization_id", UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False),
    Column("product_id", UUID(as_uuid=True), ForeignKey("products.id"), nullable=False),
    Column("product_demand_signal_id", UUID(as_uuid=True), ForeignKey("product_demand_signals.id"), nullable=True),
    Column("predicted_signal", Numeric, nullable=True),
    Column("actual_units_sold", Integer, nullable=True),
    Column("period_start", Date, nullable=False),
    Column("period_end", Date, nullable=False),
    Column("forecast_rules_version", String, nullable=True),
    Column("recorded_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("demand_signal_snapshot_id", UUID(as_uuid=True), ForeignKey("demand_signal_snapshots.id"), nullable=True),
)

# Migration 0036 — append-only (INSERT+SELECT grant only). One row per
# product-level prediction per demand_signal run; what forecast_outcomes
# scores. See jobs/forecast_outcomes.py.
demand_signal_snapshots = Table(
    "demand_signal_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("organization_id", UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False),
    Column("product_id", UUID(as_uuid=True), ForeignKey("products.id"), nullable=False),
    Column("trend_id", UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False),
    Column("product_demand_signal_id", UUID(as_uuid=True), ForeignKey("product_demand_signals.id"), nullable=True),
    Column("demand_signal", Numeric, nullable=False),
    Column("confidence", Numeric, nullable=True),
    Column("forecast_rules_version", String, nullable=False),
    Column("snapshot_date", Date, nullable=False),
    Column("created_at", TIMESTAMP(timezone=True), server_default=func.now()),
)

# --- reads (app_forecasting has SELECT only) --------------------------------
# Only the columns this service actually needs, not the full apps/api
# shape — e.g. products omits description_embedding/attributes, which
# nothing here reads.

# Migration 0026 — no RLS on this table at all (it's the platform-wide
# root, not tenant data), which is exactly why jobs/demand_signal.py reads
# it to discover which orgs exist before it can loop over them: `products`
# can't serve that purpose (RLS-protected, returns nothing with no
# app.current_org set yet — the chicken-and-egg this table's grant exists
# to break).
organizations = Table(
    "organizations",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("status", String, nullable=False),  # 'active' | 'suspended' | 'platform'
)


def active_organizations():
    """select() of every organisation id that is not suspended: the jobs' loop source.
    Suspending a client (Admin -> Organizations) stops the paid search and forecasting
    work done for them."""
    return select(organizations.c.id).where(organizations.c.status != "suspended")

trends = Table(
    "trends",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("name", String, nullable=False),
    Column("category", ARRAY(String), nullable=True),
    Column("lifecycle_stage", String, nullable=True),
)

trend_metrics = Table(
    "trend_metrics",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("trend_id", UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False),
    Column("period_date", Date, nullable=False),
    Column("signal_volume", Integer, nullable=False),
    Column("velocity", Numeric, nullable=True),
    Column("acceleration", Numeric, nullable=True),
)

trend_relevance_scores = Table(
    "trend_relevance_scores",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("trend_id", UUID(as_uuid=True), ForeignKey("trends.id"), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("opportunity", Numeric, nullable=True),
    Column("computed_at", TIMESTAMP(timezone=True), nullable=False),
)

opportunities = Table(
    "opportunities",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("trend_id", UUID(as_uuid=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("action", String, nullable=False),
)

trend_product_mapping = Table(
    "trend_product_mapping",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("trend_id", UUID(as_uuid=True), nullable=False),
    Column("product_id", UUID(as_uuid=True), nullable=False),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("match_score", Numeric, nullable=False),
)

products = Table(
    "products",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("name", String, nullable=False),
    Column("category", String, nullable=True),
    Column("sku", String, nullable=True),
    Column("status", String, nullable=False),  # 'active' | 'watchlist' (a client's market ideas)
    Column("attributes", JSONB, nullable=True),  # read for attributes["search_query"]
    Column("created_at", TIMESTAMP(timezone=True)),
)

forecast_rules = Table(
    "forecast_rules",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("version", String, nullable=False),
    Column("params_json", JSONB, nullable=False),
    Column("active", Boolean, nullable=False),
)

sales_history = Table(
    "sales_history",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("product_id", UUID(as_uuid=True), nullable=True),
    Column("sale_date", Date, nullable=False),
    Column("units_sold", Integer, nullable=False),
)

# --- job_runs (app_forecasting has SELECT+INSERT+UPDATE) -------------------
# Migration 0028 — Sprint 14. The SAME table apps/api's own
# app/jobs.py::track_job() writes (platform-wide, no RLS, no per-service
# ownership — a job run isn't any one org's data regardless of which
# service produced it), not a forecasting-engine-private copy. Admin
# Monitoring's existing "one row per job_name" query needs no changes at
# all to show this service's jobs once they start writing here.

job_runs = Table(
    "job_runs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("job_name", String, nullable=False),
    Column("started_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
    Column("status", String, nullable=False, server_default="running"),
    # Float, not Numeric — matches apps/api's app/models.py::JobRun's own
    # `Mapped[float | None]` inference exactly (a bare Python `float`
    # annotation maps to Postgres double precision, not NUMERIC); this
    # table is created by apps/api's own migration, so this declaration
    # has to match the real column type, not just "a number type".
    Column("duration_seconds", Float, nullable=True),
    Column("error_message", Text, nullable=True),
    Column("result_json", JSONB, nullable=True),
)

# --- keyword_search_volume (app_forecasting has SELECT+INSERT+UPDATE) ------
# Migration 0025 — the global keyword cache (§4's "cache by keyword, not
# by (org, product)"). Platform-wide, no RLS: a keyword's search volume
# isn't any org's data.

keyword_search_volume = Table(
    "keyword_search_volume",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("keyword", String, nullable=False, unique=True),
    Column("search_volume", Integer, nullable=True),
    Column("search_volume_growth_pct", Numeric, nullable=True),
    Column("source", String, nullable=False, server_default="dataforseo_clickstream_bulk"),
    Column("fetched_at", TIMESTAMP(timezone=True), server_default=func.now()),
)

# --- keyword_market_trends (app_forecasting has SELECT+INSERT+UPDATE) ------
# Migration 0050 — one Google Trends reading per search keyword, global (no RLS)
# like keyword_search_volume; apps/api only reads it.

# SELECT-only (migration 0080) — the phrases the API publishes for the collectors: clients' products and market ideas, rank order.
collector_seed_keywords = Table(
    "collector_seed_keywords",
    metadata,
    Column("keyword", String, primary_key=True),
    Column("rank", Integer, nullable=False),
)

# SELECT, INSERT, DELETE (migration 0080) — keyword dynamics per phrase (app/jobs/keyword_dynamics_refresh.py), read by apps/api.
keyword_dynamics = Table(
    "keyword_dynamics",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("phrase", String, nullable=False),
    Column("marketplace", String, nullable=False),
    Column("keyword", String, nullable=False),
    Column("search_volume", Integer, nullable=True),
    Column("monthly", JSONB, nullable=True),
    Column("change_3m_pct", Numeric, nullable=True),
    Column("intent", String, nullable=True),
    Column("difficulty", Integer, nullable=True),
    Column("cpc", Numeric(10, 2), nullable=True),
    Column("clicks", Integer, nullable=True),
    Column("impressions", Integer, nullable=True),
    UniqueConstraint("captured_on", "phrase", "marketplace", "keyword", name="uq_keyword_dynamics_capture"),
)

# SELECT-only (migration 0076) — a search phrase for each Best Sellers chart product, written by apps/api.
market_product_phrases = Table(
    "market_product_phrases",
    metadata,
    Column("asin", String, primary_key=True),
    Column("phrase", String),
    Column("last_seen_on", Date),
)

keyword_market_trends = Table(
    "keyword_market_trends",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("keyword", String, nullable=False, unique=True),
    Column("status", String, nullable=False),  # ok | no_data | failed
    Column("source", String, nullable=True),  # dataforseo | pytrends
    Column("score", Numeric, nullable=True),
    Column("direction", String, nullable=True),
    Column("metrics", JSONB, nullable=True),
    Column("series", JSONB, nullable=True),
    Column("cost_usd", Numeric, nullable=False, server_default="0"),
    Column("error", Text, nullable=True),
    Column("fetched_at", TIMESTAMP(timezone=True), server_default=func.now(), nullable=False),
)

# --- keyword_seasonal_outlook (app_forecasting has SELECT+INSERT+UPDATE) --------
# Migration 0066 — the seasonal read per search keyword (app/seasonal_outlook.py): derived numbers only, never the monthly
# series. Global (no RLS) like keyword_search_volume; apps/api only reads it.

keyword_seasonal_outlook = Table(
    "keyword_seasonal_outlook",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("keyword", String, nullable=False, unique=True),
    Column("signal", String, nullable=False),  # ramp | dip | none | insufficient
    Column("as_of", Date, nullable=True),  # first day of the newest month the read is based on
    Column("searches_3m", Integer, nullable=True),
    Column("last_year_pct", Numeric, nullable=True),
    Column("two_years_ago_pct", Numeric, nullable=True),
    Column("months_of_history", SmallInteger, nullable=True),
    Column("note", String, nullable=True),
    Column("computed_at", TIMESTAMP(timezone=True), server_default=func.now(), nullable=False),
)


@asynccontextmanager
async def session():
    """A fresh engine per call, not a shared module-level one — this is
    apps/api's app/db.py::fresh_worker_session's exact fix, copied for the
    exact same reason: this service's Celery tasks wrap their async body
    in `asyncio.run()` (app/tasks.py), which spins up a brand-new event
    loop on every single task invocation. asyncpg's connection pool binds
    to whichever loop first touches it, so a shared engine reused across
    two invocations of the same long-lived worker process raises "Future
    attached to a different loop" on the second one — apps/api hit this
    for real before fixing it this way (see that module's own docstring),
    and apps/ingestion-engine hit it live too before switching to NullPool
    (2026-09-27). The extra connection-pool spin-up per call doesn't
    matter at the volumes these weekly jobs run at.
    """
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as db:
            yield db
    finally:
        await engine.dispose()


async def set_tenant(db: AsyncSession, organization_id: uuid.UUID | str) -> None:
    """Scope the current transaction to one org for RLS (BR-009) — call
    before every read/write against product_demand_signals/
    forecast_outcomes/sales_history inside a per-org loop. See this
    module's own docstring for why this is a near-duplicate of apps/api's
    app/db.py::set_tenant rather than a shared import."""
    org_uuid = organization_id if isinstance(organization_id, uuid.UUID) else uuid.UUID(str(organization_id))
    await db.execute(text(f"SET LOCAL app.current_org = '{org_uuid}'"))
