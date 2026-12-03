"""A Flipkart product id (FSN) per product, so the India rank tracker, listing gaps and velocity can find the client's own Flipkart listing.

Revision ID: 0108_product_flipkart_fsn
Revises: 0107_meta_ad_counts
Create Date: 2026-12-02

Flipkart's search results (the product scraper's `search` source, marketplace_listing_snapshots) and category pages carry each product's
FSN, the 16-character id sellers see in Seller Hub. A product's SKU is the client's own code and its ASIN is Amazon's, so the FSN needs
its own field: given on the product form or as a catalog column. Nullable: US products and products not on Flipkart have none.
products already carries RLS (BR-009).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0108_product_flipkart_fsn"
down_revision: Union[str, None] = "0107_meta_ad_counts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("products", sa.Column("flipkart_fsn", sa.String(16), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "flipkart_fsn")
