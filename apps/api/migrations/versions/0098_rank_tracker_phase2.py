"""rank tracker, phase 2 (docs/KEYWORD_RANK_TRACKER_PROMPT.md): sponsored places, competitors, and rank events for alerts.

Revision ID: 0098_rank_tracker_phase2
Revises: 0097_rank_tracker
Create Date: 2026-11-04

  amazon_sponsored_snapshots   the sponsored (ad) listings of each Amazon search the ingestion engine already buys, until now thrown away:
                               one row per (day, phrase, ASIN), its best place on the whole page. Kept apart from amazon_listing_snapshots
                               so the pages that read organic listings (Discover, Deals, market upside) never see an ad as a listing.
                               Market data, platform-wide: no organisation id, no RLS (like amazon_listing_snapshots).
  tracked_competitors          a competitor ASIN a client follows next to one of its products. Tenant-scoped (RLS).
  rank_events                  a rank change worth telling the client about (moved N places, into or out of the top 10, dropped out of the
                               results, found again), kept so the same change is never sent twice and the alert rules can deliver it.
                               Tenant-scoped (RLS).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0098_rank_tracker_phase2"
down_revision: Union[str, None] = "0097_rank_tracker"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

POLICY = """
    CREATE POLICY tenant_isolation ON {table}
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def _tenant(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(POLICY.format(table=table))
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO app_user")
    op.execute(f"GRANT SELECT ON {table} TO app_admin")


def upgrade() -> None:
    op.create_table(
        "amazon_sponsored_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("asin", sa.String(10), nullable=False),
        sa.Column("page_rank", sa.Integer, nullable=False),  # place on the whole page (DataForSEO rank_absolute of the amazon_paid item)
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("captured_on", "phrase", "asin", name="uq_amazon_sponsored_capture"),
    )
    op.create_index("ix_amazon_sponsored_phrase_day", "amazon_sponsored_snapshots", ["phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON amazon_sponsored_snapshots TO app_ingestion")
    op.execute("GRANT SELECT ON amazon_sponsored_snapshots TO app_user, app_admin")

    op.create_table(
        "tracked_competitors",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asin", sa.String(10), nullable=False),
        sa.Column("label", sa.String(80), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("asin = upper(asin) AND length(asin) = 10", name="ck_tracked_competitors_asin"),
        sa.UniqueConstraint("product_id", "asin", name="uq_tracked_competitors_product_asin"),
    )
    op.create_index("ix_tracked_competitors_org", "tracked_competitors", ["organization_id"])
    _tenant("tracked_competitors")

    op.create_table(
        "rank_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("phrase", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("rank", sa.Integer, nullable=True),
        sa.Column("rank_before", sa.Integer, nullable=True),
        sa.Column("before_on", sa.Date, nullable=True),
        sa.Column("depth", sa.Integer, nullable=True),
        sa.Column("notified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("notify_status", sa.String(10), nullable=True),  # sent | failed | skipped
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('moved_up', 'moved_down', 'entered_top10', 'left_top10', 'dropped_out', 'found')", name="ck_rank_events_kind"),
        sa.UniqueConstraint("product_id", "phrase", "captured_on", "kind", name="uq_rank_events_capture"),
    )
    op.create_index("ix_rank_events_org_day", "rank_events", ["organization_id", "captured_on"])
    _tenant("rank_events")


def downgrade() -> None:
    op.drop_table("rank_events")
    op.drop_table("tracked_competitors")
    op.drop_table("amazon_sponsored_snapshots")
