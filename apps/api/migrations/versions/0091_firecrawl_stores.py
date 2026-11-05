"""Competitor stores read through Firecrawl Cloud (apps/ingestion-engine app/connectors/store_catalog.py).

Revision ID: 0091_firecrawl_stores
Revises: 0090_scoring_rules_v3_2_draft
Create Date: 2026-10-25

collector_scrape_targets: the store domains the collector may read. Platform-wide (a store is the same for every client), so no
organisation id and no row-level security, like tracked_creators. apps/api publishes competitor domains from the business profiles as
`pending` (source client); an admin adds domains, approves, rejects and sets allow_stealth (the paid anti-bot proxy). The engine
(app_ingestion) may update only its own crawl columns: it can mark a store blocked (blocked_at) but never approve one or turn on
stealth, so status and allow_stealth stay admin-only. product_url_pattern and locale_path come from the 2026-10-25 probe
(docs/FIRECRAWL_PROBE_2026-10-25.md): product links differ per site, and international sites' maps mix countries.

competitor_product_snapshots: one row per product per store per day, INSERT-only and idempotent per (captured_on, domain, product_key),
like amazon_listing_snapshots. Short facts only (title at most 300 characters, no page text): docs/DATA_ACQUISITION_TIERS.md rules 2 and 5.

Seeds the firecrawl_store source (Admin -> Sources) and the firecrawl switch, both OFF, and queues the competitor domains already in
business profiles as pending.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0091_firecrawl_stores"
down_revision: Union[str, None] = "0090_scoring_rules_v3_2_draft"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"
# What the engine may change on a target: what it learned while reading, never the admin's decisions.
ENGINE_COLUMNS = ("kind", "robots_checked_at", "robots_allows", "last_crawled_at", "consecutive_failures", "last_error", "blocked_at",
                  "crawl_cursor", "product_count", "catalogue_complete", "updated_at")


def upgrade() -> None:
    op.create_table(
        "collector_scrape_targets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("domain", sa.String, nullable=False, unique=True),
        sa.Column("kind", sa.String, nullable=False, server_default="unknown"),  # unknown until the first read finds products.json or not
        sa.Column("status", sa.String, nullable=False, server_default="pending"),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("allow_stealth", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("product_url_pattern", sa.Text, nullable=True),  # a regex for this site's product links (generic stores)
        sa.Column("locale_path", sa.String, nullable=True),  # keep only links containing this, e.g. "/us/en/"
        sa.Column("suggested_name", sa.String, nullable=True),  # the competitor name a client typed
        sa.Column("notes", sa.Text, nullable=True),
        sa.Column("robots_checked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("robots_allows", sa.Boolean, nullable=True),
        sa.Column("last_crawled_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("consecutive_failures", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text, nullable=True),
        sa.Column("blocked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("crawl_cursor", postgresql.JSONB, nullable=True),  # where an unfinished read resumes
        sa.Column("product_count", sa.Integer, nullable=True),
        # The last finished read saw the whole catalogue (not capped, nothing refused): only then can a product be "new at" the store.
        sa.Column("catalogue_complete", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("added_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("domain = lower(domain) AND domain !~ '[/:@ ]'", name="ck_scrape_targets_domain"),
        sa.CheckConstraint("kind IN ('unknown', 'shopify', 'generic')", name="ck_scrape_targets_kind"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected', 'blocked')", name="ck_scrape_targets_status"),
        sa.CheckConstraint("source IN ('client', 'admin')", name="ck_scrape_targets_source"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON collector_scrape_targets TO app_user")
    op.execute("GRANT SELECT ON collector_scrape_targets TO app_admin")
    op.execute(f"GRANT SELECT ON collector_scrape_targets TO {INGESTION_ROLE}")
    op.execute(f"GRANT UPDATE ({', '.join(ENGINE_COLUMNS)}) ON collector_scrape_targets TO {INGESTION_ROLE}")

    op.create_table(
        "competitor_product_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("domain", sa.String, nullable=False),
        sa.Column("product_key", sa.String, nullable=False),
        sa.Column("url", sa.Text, nullable=True),
        sa.Column("title", sa.String(300), nullable=True),
        sa.Column("brand", sa.String(120), nullable=True),
        sa.Column("product_type", sa.String(120), nullable=True),
        sa.Column("tags", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("price", sa.Numeric(12, 2), nullable=True),
        sa.Column("compare_at_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("availability", sa.String(20), nullable=True),  # in_stock | out_of_stock | preorder | unknown
        sa.Column("rating", sa.Numeric(3, 1), nullable=True),
        sa.Column("reviews", sa.Integer, nullable=True),
        sa.Column("image_url", sa.Text, nullable=True),
        sa.Column("collector_run_id", sa.String, nullable=True),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("captured_on", "domain", "product_key", name="uq_competitor_snapshots_day_product"),
    )
    op.create_index("ix_competitor_snapshots_domain_product", "competitor_product_snapshots", ["domain", "product_key"])
    op.execute(f"GRANT SELECT, INSERT ON competitor_product_snapshots TO {INGESTION_ROLE}")
    op.execute("GRANT SELECT ON competitor_product_snapshots TO app_user, app_admin")

    op.execute(
        "INSERT INTO trend_sources (name, category, status, enabled, legal_basis) VALUES "
        "('firecrawl_store', 'marketplace', 'DISABLED', false, 'Competitor stores'' public product pages read through Firecrawl Cloud: approved "
        "domains only, robots.txt checked, one request at a time per site, short facts only (docs/DATA_ACQUISITION_TIERS.md).') "
        "ON CONFLICT (name) DO NOTHING"
    )
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('firecrawl', false) ON CONFLICT (name) DO NOTHING")
    # Competitor domains clients already typed queue as pending, as a profile save does from now on (app/routers/admin_stores.py).
    op.execute(r"""
        INSERT INTO collector_scrape_targets (domain, source, status)
        SELECT DISTINCT d, 'client', 'pending' FROM (
            SELECT regexp_replace(split_part(split_part(split_part(regexp_replace(lower(trim(c)), '^https?://', ''), '/', 1), '?', 1), '#', 1), '^www\.', '') AS d
            FROM business_profiles, unnest(competitors) AS c
        ) x
        WHERE d ~ '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$' AND length(d) BETWEEN 4 AND 253
        ON CONFLICT (domain) DO NOTHING
    """)


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'firecrawl'")
    op.execute("DELETE FROM trend_sources WHERE name = 'firecrawl_store'")
    op.drop_index("ix_competitor_snapshots_domain_product", table_name="competitor_product_snapshots")
    op.drop_table("competitor_product_snapshots")
    op.drop_table("collector_scrape_targets")
