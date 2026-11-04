"""rank tracker, phase 1 (docs/KEYWORD_RANK_TRACKER_PROMPT.md): organic rank on Amazon snapshots, and the phrases a client tracks per product.

Revision ID: 0097_rank_tracker
Revises: 0096_scrape_feed_sources
Create Date: 2026-11-04

  amazon_listing_snapshots.organic_rank   the listing's place among the organic results only (DataForSEO `rank_group` of an `amazon_serp`
                                          item). `rank` stays the place on the whole page, sponsored slots included: on amazon.in 35 to 53
                                          of 50 organic listings were pushed down by ads (checked 2026-11-01). NULL on rows written before
                                          this migration; the rank tracker then falls back to `rank` and says so.
  tracked_keywords                        a phrase a client follows for one of its products, beyond the product's own phrase (which is
                                          always tracked). Tenant-scoped (RLS). A phrase is only read while it is one of the clients'
                                          phrases the collectors already search; reading new phrases is a paid phase-3 option.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0097_rank_tracker"
down_revision: Union[str, None] = "0096_scrape_feed_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON tracked_keywords
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.add_column("amazon_listing_snapshots", sa.Column("organic_rank", sa.Integer, nullable=True))
    op.create_table(
        "tracked_keywords",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phrase", sa.String(100), nullable=False),
        sa.Column("tag", sa.String(40), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("phrase = lower(btrim(phrase)) AND phrase <> ''", name="ck_tracked_keywords_phrase"),
        sa.UniqueConstraint("product_id", "phrase", name="uq_tracked_keywords_product_phrase"),
    )
    op.create_index("ix_tracked_keywords_org", "tracked_keywords", ["organization_id"])
    op.execute("ALTER TABLE tracked_keywords ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tracked_keywords FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON tracked_keywords TO app_user")
    op.execute("GRANT SELECT ON tracked_keywords TO app_admin")


def downgrade() -> None:
    op.drop_table("tracked_keywords")
    op.drop_column("amazon_listing_snapshots", "organic_rank")
