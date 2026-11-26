"""A launch date per product, so a new product can be forecast from how the client's similar products sold after their own launch.

Revision ID: 0105_product_launch_date
Revises: 0103_signal_entity_index
Create Date: 2026-11-26

A sales file cannot say when a product launched: an established product's first uploaded week is not its launch week
(app/lookalikes.py). The client gives it on the product form or as a catalog column. Nullable: most products have none,
and a date in the future is allowed (a product announced but not yet on sale). products already carries RLS (BR-009).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0105_product_launch_date"
down_revision: Union[str, None] = "0103_signal_entity_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("products", sa.Column("launch_date", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("products", "launch_date")
