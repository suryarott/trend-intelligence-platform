"""Best-seller product snapshots: the product page facts of the top 10 of each Amazon Best Sellers chart, one row per product per day,
and the scraper's `amazon_products` source in Admin -> Sources.

Revision ID: 0106_bestseller_product_snapshots
Revises: 0105_product_launch_date
Create Date: 2026-12-01

Filled by the ingestion engine from the product scraper's `amazon_products` feed (its adapters/amazon_products.py, feed v7): Amazon's Best
Sellers Rank in the main category and up to 4 sub-category ranks, "bought in past month", price and MRP, rating and count, seller, date
first available. With the daily chart readings in marketplace_listing_snapshots this is the velocity snapshot: app/category_charts.py
compares a product's Best Sellers Rank with its reading at least 7 days older. Amazon gives no unit sales and none are estimated here.

Market data shared by every client, like marketplace_listing_snapshots: no organisation id, no row-level security, short facts only.
One row per (country, day, ASIN): a product on several charts is read once a day; `chart` is the best-ranked chart it was read for.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0106_bestseller_product_snapshots"
down_revision: Union[str, None] = "0105_product_launch_date"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BASIS = ("Our scraper: the public, logged-out Amazon product pages of the top 10 of each Best Sellers chart (amazon.com and amazon.in), "
         "plain HTTP with an honest user agent from its own server. Amazon''s terms forbid automated access; the owner accepts the risk "
         "(decisions 2026-11-02 and 2026-12-01); a blocked page is rested and reported, never forced; short facts only.")


def upgrade() -> None:
    op.create_table(
        "bestseller_product_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("country", sa.String(2), nullable=False),  # US, IN
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("asin", sa.String(10), nullable=False),
        sa.Column("chart", sa.String(200), nullable=False),  # the chart code it was read for, e.g. bestsellers/kitchen
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("brand", sa.String(120), nullable=True),
        sa.Column("price", sa.Numeric(12, 2), nullable=True),
        sa.Column("mrp", sa.Numeric(12, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("rating", sa.Numeric(3, 1), nullable=True),
        sa.Column("rating_count", sa.Integer, nullable=True),
        sa.Column("in_stock", sa.Boolean, nullable=True),
        sa.Column("bought_past_month", sa.Integer, nullable=True),
        sa.Column("bsr", sa.Integer, nullable=True),
        sa.Column("bsr_category", sa.String(120), nullable=True),
        sa.Column("sub_ranks", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("seller", sa.String(120), nullable=True),
        sa.Column("first_available", sa.String(40), nullable=True),  # as the page writes it ("April 20, 2023", "2 March 2021")
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("image_url", sa.Text, nullable=True),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("country = upper(country)", name="ck_bestseller_products_country"),
        sa.CheckConstraint("(bsr IS NULL OR bsr > 0) AND (price IS NULL OR price >= 0)", name="ck_bestseller_products_numbers"),
        sa.UniqueConstraint("country", "captured_on", "asin", name="uq_bestseller_products_capture"),
    )
    op.create_index("ix_bestseller_products_asin", "bestseller_product_snapshots", ["country", "asin", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON bestseller_product_snapshots TO app_user, app_ingestion")
    op.execute("GRANT SELECT ON bestseller_product_snapshots TO app_admin")
    op.execute("INSERT INTO trend_sources (name, category, status, enabled, legal_basis) "
               f"VALUES ('scrape_amazon_products', 'marketplace', 'STUB', true, '{BASIS}') ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'scrape_amazon_products'")
    op.drop_index("ix_bestseller_products_asin", table_name="bestseller_product_snapshots")
    op.drop_table("bestseller_product_snapshots")
