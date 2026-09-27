"""products.image_url — a picture for the catalog's product cards.

Revision ID: 0039_product_image_url
Revises: 0038_admin_pilot_metrics_grants
Create Date: 2026-09-27

Optional: supplied by the client (catalog CSV `image_url` column or the
manual add form), or by a later product-enrichment source. The web
catalog falls back to a generic per-category illustration when it's NULL.
Only http(s) URLs are accepted (app/routers/products.py validates on write).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0039_product_image_url"
down_revision: Union[str, None] = "0038_admin_pilot_metrics_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("products", sa.Column("image_url", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("products", "image_url")
