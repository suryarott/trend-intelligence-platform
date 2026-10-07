"""amazon_listing_snapshots: what Amazon US shows for a client's search phrase, one snapshot per phrase per collection.

Revision ID: 0061_amazon_listing_snapshots
Revises: 0060_platform_switches
Create Date: 2026-10-07

DataForSEO's Amazon search results (about 50 listings a search, $0.003) carry, per listing, the price, rating, review count and Amazon's
own rounded "bought in the past month". The ingestion engine takes one snapshot per phrase about every 6 days (app/connectors/amazon_products.py);
two snapshots a week apart show which listings are selling more than before. Public marketplace data, the same for every client, so no
organization_id and no row-level security (like social_hashtag_counters). The engine also reads platform_switches, so the new Admin switch
for this collector reaches it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0061_amazon_listing_snapshots"
down_revision: Union[str, None] = "0060_platform_switches"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"


def upgrade() -> None:
    op.create_table(
        "amazon_listing_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("phrase", sa.String, nullable=False),  # the client search phrase that was searched
        sa.Column("asin", sa.String, nullable=False),
        sa.Column("rank", sa.Integer, nullable=True),  # position in the results
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("price", sa.Numeric(10, 2), nullable=True),
        sa.Column("rating", sa.Numeric(3, 1), nullable=True),
        sa.Column("reviews", sa.Integer, nullable=True),
        sa.Column("bought_past_month", sa.Integer, nullable=True),  # Amazon's own figure, rounded (100s, then 1,000s, then 10,000s...)
        sa.Column("best_seller", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("amazon_choice", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("captured_on", "phrase", "asin", name="uq_amazon_snapshot_day_phrase_asin"),
    )
    op.create_index("ix_amazon_snapshots_phrase_day", "amazon_listing_snapshots", ["phrase", "captured_on"])
    op.execute(f"GRANT SELECT, INSERT ON amazon_listing_snapshots TO {INGESTION_ROLE}")
    op.execute("GRANT SELECT ON amazon_listing_snapshots TO app_user, app_admin")
    op.execute(f"GRANT SELECT ON platform_switches TO {INGESTION_ROLE}")
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('amazon_snapshots', true) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'amazon_snapshots'")
    op.execute(f"REVOKE SELECT ON platform_switches FROM {INGESTION_ROLE}")
    op.execute("REVOKE SELECT ON amazon_listing_snapshots FROM app_user, app_admin")
    op.execute(f"REVOKE SELECT, INSERT ON amazon_listing_snapshots FROM {INGESTION_ROLE}")
    op.drop_index("ix_amazon_snapshots_phrase_day", table_name="amazon_listing_snapshots")
    op.drop_table("amazon_listing_snapshots")
