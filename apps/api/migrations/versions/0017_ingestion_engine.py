"""Ingestion engine split-out — staged_raw_signals, staged_products, and
the app_ingestion role.

Revision ID: 0017_ingestion_engine
Revises: 0016_source_legal_basis
Create Date: 2026-09-06

The new `ingestion-engine` service (Playwright scraping + the Google
Trends/Reddit connectors, relocated out of apps/api — see its own
README) is a pure producer: it never touches organizations, RLS, or
anything tenant-scoped, and it never talks to the main app over HTTP.
It writes to exactly two platform-wide staging tables here, through a
role that can only INSERT/SELECT on those two tables and nothing else
in the schema — least privilege, matching app_admin's own "extending
migration 0001's two roles, on purpose" pattern.

app_user (apps/api's own role) gets SELECT + UPDATE on both — its new
`app/tasks/staged_ingestion.py` reads unprocessed rows and stamps
`processed_at`, same soft-consume shape as everything else in this
schema (nothing here gets hard-deleted, matching job_runs/audit_logs).

Neither staging table carries organization_id — this is pre-pipeline,
platform-wide raw material, not yet anyone's tenant data.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017_ingestion_engine"
down_revision: Union[str, None] = "0016_source_legal_basis"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"
INGESTION_ROLE = "app_ingestion"
INGESTION_ROLE_PASSWORD = "app_ingestion_local_pw"  # local-dev-only, see migration 0001's same note


def upgrade() -> None:
    op.create_table(
        "staged_raw_signals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        # Same source vocabulary raw_signals already uses — 'google_trends' |
        # 'reddit' | 'web_scraping' — the engine writes here, app/tasks/
        # staged_ingestion.py hands it to the *existing*
        # app/ingestion/common.py::ingest_raw_signals() unchanged, so a row
        # gets identical spam/language/dedup/embed treatment regardless of
        # which side of the service boundary produced it.
        sa.Column("source", sa.String, nullable=False),
        sa.Column("external_id", sa.String, nullable=True),
        sa.Column("raw_text", sa.Text, nullable=False),
        sa.Column("engagement", sa.Integer, nullable=True),
        sa.Column("scraped_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        # NULL = not yet picked up. Stamped, not deleted, by
        # staged_ingestion.py — same soft-consume shape as the rest of this
        # schema (job_runs, audit_logs never get hard-deleted either).
        sa.Column("processed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_staged_raw_signals_unprocessed", "staged_raw_signals", ["scraped_at"], postgresql_where=sa.text("processed_at IS NULL")
    )
    op.create_index(
        "ix_staged_raw_signals_source_external_id",
        "staged_raw_signals",
        ["source", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )

    op.create_table(
        "staged_products",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("external_id", sa.String, nullable=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("description", sa.Text, nullable=True),
        sa.Column("price", sa.Numeric(10, 2), nullable=True),
        sa.Column("currency", sa.String, nullable=True),
        # Raw scraped category text — deliberately NOT validated against
        # app/llm.py's CATEGORY_TAXONOMY here. Mapping scraped category
        # strings onto that taxonomy is real classification work, better
        # done once (in the main app, alongside how raw_signals already get
        # classified) than duplicated inside the scraper.
        sa.Column("category", sa.String, nullable=True),
        sa.Column("product_url", sa.String, nullable=True),
        sa.Column("image_url", sa.String, nullable=True),
        sa.Column("scraped_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("processed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_staged_products_unprocessed", "staged_products", ["scraped_at"], postgresql_where=sa.text("processed_at IS NULL")
    )
    op.create_index(
        "ix_staged_products_source_external_id",
        "staged_products",
        ["source", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )

    # --- app_ingestion role: NOSUPERUSER, no BYPASSRLS needed (these two
    # tables carry no organization_id / RLS at all) ---------------------
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{INGESTION_ROLE}') THEN
                CREATE ROLE {INGESTION_ROLE} LOGIN PASSWORD '{INGESTION_ROLE_PASSWORD}';
            END IF;
        END
        $$;
        """
    )
    op.execute(f"GRANT SELECT, INSERT ON staged_raw_signals, staged_products TO {INGESTION_ROLE}")
    op.execute(f"GRANT SELECT, UPDATE ON staged_raw_signals, staged_products TO {APP_ROLE}")

    # New source row for the scraper specifically — google_trends/reddit
    # rows (migration 0013) are untouched, since raw_signals.source keeps
    # the same values regardless of which service now produces them.
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'web_scraping', 'search', 'STUB', false,
            'Generic Playwright/httpx scraper against an operator-supplied target list '
            '(apps/ingestion-engine/scraping) — ships with zero default targets. Each URL '
            'the operator adds is that operator''s own robots.txt/ToS decision, the same way '
            'GOOGLE_TRENDS_CONNECTOR_ENABLED/REDDIT_CONNECTOR_ENABLED are. Ships pointed at '
            'https://books.toscrape.com and https://quotes.toscrape.com by default for the '
            'live smoke test only (real domains built for scraping practice, not a production target).'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'web_scraping'")
    op.execute(f"REVOKE SELECT, INSERT ON staged_raw_signals, staged_products FROM {INGESTION_ROLE}")
    op.execute(f"REVOKE SELECT, UPDATE ON staged_raw_signals, staged_products FROM {APP_ROLE}")
    op.execute(f"DROP ROLE IF EXISTS {INGESTION_ROLE}")
    op.drop_table("staged_products")
    op.drop_table("staged_raw_signals")
