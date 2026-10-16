"""Product images for Amazon listings and Best Sellers chart products (owner, 2026-10-15: images instead of bare links).

Revision ID: 0079_listing_images
Revises: 0078_competitor_discounts
Create Date: 2026-10-15

The collectors already received an image link for each product and dropped it. The page shows it from Amazon's own image server
(nothing is copied or stored but the link); a missing or broken link falls back to a placeholder. Google Shopping offers keep theirs
inside merchant_search_prices.offers (JSONB) as image_url, so they need no column.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0079_listing_images"
down_revision: Union[str, None] = "0078_competitor_discounts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("amazon_listing_snapshots", sa.Column("image_url", sa.Text, nullable=True))
    op.add_column("amazon_bestseller_snapshots", sa.Column("image_url", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("amazon_bestseller_snapshots", "image_url")
    op.drop_column("amazon_listing_snapshots", "image_url")
