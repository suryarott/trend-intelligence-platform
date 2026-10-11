"""amazon_bestseller_snapshots: Amazon US Best Sellers charts, one row per product per chart per collection.

Revision ID: 0068_amazon_bestseller_snapshots
Revises: 0067_creator_watches
Create Date: 2026-10-11

What sells across the market (the market-wide half of "trendy"), as opposed to amazon_listing_snapshots, which is what sells under a client's own
phrases. The ingestion engine reads one chart per Amazon department about every 6 days (app/connectors/amazon_bestsellers.py, Apify); two
snapshots a week apart show which products climb, which are new on a chart and which fall (apps/api app/bestsellers.py). Rank is Amazon's own
and there are no sales numbers. Public marketplace data, the same for every client, so no organization_id and no row-level security (like
amazon_listing_snapshots); each chart carries the industry it belongs to, so a client sees the charts of the industries it chose.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0068_amazon_bestseller_snapshots"
down_revision: Union[str, None] = "0067_creator_watches"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"


def upgrade() -> None:
    op.create_table(
        "amazon_bestseller_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("marketplace", sa.String, nullable=False, server_default="com"),
        sa.Column("list_key", sa.String, nullable=False),  # Amazon's own code for the chart, e.g. "pet-supplies/2975312011"
        sa.Column("list_label", sa.String, nullable=False),  # what a client reads, e.g. "Dog supplies"
        sa.Column("industry", sa.String, nullable=False),  # one of the app's industries (organizations.industries)
        sa.Column("rank", sa.Integer, nullable=False),  # Amazon's own position on the chart; gaps are kept
        sa.Column("asin", sa.String, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("price", sa.Numeric(10, 2), nullable=True),
        sa.Column("rating", sa.Numeric(3, 1), nullable=True),
        sa.Column("reviews", sa.Integer, nullable=True),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("captured_on", "marketplace", "list_key", "asin", name="uq_bestseller_day_market_list_asin"),
    )
    op.create_index("ix_bestseller_list_day", "amazon_bestseller_snapshots", ["list_key", "captured_on"])
    op.create_index("ix_bestseller_industry", "amazon_bestseller_snapshots", ["industry"])
    op.execute(f"GRANT SELECT, INSERT ON amazon_bestseller_snapshots TO {INGESTION_ROLE}")
    op.execute("GRANT SELECT ON amazon_bestseller_snapshots TO app_user, app_admin")
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('amazon_bestsellers', true) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'amazon_bestsellers'")
    op.execute("REVOKE SELECT ON amazon_bestseller_snapshots FROM app_user, app_admin")
    op.execute(f"REVOKE SELECT, INSERT ON amazon_bestseller_snapshots FROM {INGESTION_ROLE}")
    op.drop_index("ix_bestseller_industry", table_name="amazon_bestseller_snapshots")
    op.drop_index("ix_bestseller_list_day", table_name="amazon_bestseller_snapshots")
    op.drop_table("amazon_bestseller_snapshots")
