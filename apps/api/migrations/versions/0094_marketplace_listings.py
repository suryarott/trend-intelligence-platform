"""Marketplace listing snapshots: one table for every marketplace page we capture (India version 1, docs/INDIA_RELEASE_PLAN.md).

Revision ID: 0094_marketplace_listings
Revises: 0093_store_ai_extraction
Create Date: 2026-10-27

One row per product per captured listing page (a search, a category, a best-seller or new-arrivals list) per day. Filled from three places, recorded in
`source`:
- `upload`: an admin's manual upload (Admin -> Market data), for marketplaces the collectors cannot read (Meesho, Ajio, TataCliq, quick commerce);
- `collector`: our own fetch (the Flipkart collector);
- `apify`: an Apify actor (Flipkart search rankings).

Market data shared by every client of the market, like amazon_listing_snapshots: no organisation id and no row-level security. Short facts only
(title at most 300 characters, no review text, no buyer data): docs/DATA_ACQUISITION_TIERS.md rules 2 and 5. Idempotent per (marketplace, country,
day, page type, query, city, product): a second upload of the same capture adds nothing. `city` is '' outside quick commerce, so it can be part of the key.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0094_marketplace_listings"
down_revision: Union[str, None] = "0093_store_ai_extraction"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "marketplace_listing_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("marketplace", sa.String(40), nullable=False),  # flipkart, meesho, ajio, tatacliq, blinkit... lower case
        sa.Column("country", sa.String(2), nullable=False),  # US, IN, CA
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("page_type", sa.String(20), nullable=False),
        sa.Column("query", sa.String(200), nullable=False),  # the search phrase or the category name
        sa.Column("city", sa.String(80), nullable=False, server_default=""),
        sa.Column("pincode", sa.String(12), nullable=True),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("product_id", sa.String(120), nullable=False),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("brand", sa.String(120), nullable=True),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("mrp", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("rating", sa.Numeric(3, 1), nullable=True),
        sa.Column("rating_count", sa.Integer, nullable=True),
        sa.Column("in_stock", sa.Boolean, nullable=True),
        sa.Column("badges", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("seller", sa.String(120), nullable=True),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("image_url", sa.Text, nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("page_type IN ('search', 'category', 'bestseller', 'new_arrivals')", name="ck_marketplace_listings_page_type"),
        sa.CheckConstraint("source IN ('upload', 'collector', 'apify')", name="ck_marketplace_listings_source"),
        sa.CheckConstraint("marketplace = lower(marketplace) AND country = upper(country)", name="ck_marketplace_listings_case"),
        sa.CheckConstraint("rank > 0 AND price >= 0", name="ck_marketplace_listings_numbers"),
        sa.UniqueConstraint("marketplace", "country", "captured_on", "page_type", "query", "city", "product_id", name="uq_marketplace_listings_capture"),
    )
    op.create_index("ix_marketplace_listings_query", "marketplace_listing_snapshots", ["country", "marketplace", "query", "captured_on"])
    op.create_index("ix_marketplace_listings_product", "marketplace_listing_snapshots", ["marketplace", "product_id", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON marketplace_listing_snapshots TO app_user, app_ingestion")
    op.execute("GRANT SELECT ON marketplace_listing_snapshots TO app_admin")


def downgrade() -> None:
    op.drop_index("ix_marketplace_listings_product", table_name="marketplace_listing_snapshots")
    op.drop_index("ix_marketplace_listings_query", table_name="marketplace_listing_snapshots")
    op.drop_table("marketplace_listing_snapshots")
