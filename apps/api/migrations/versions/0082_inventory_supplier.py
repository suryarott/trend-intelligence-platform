"""Who supplies a product, so the Buy List can be split into one order per supplier (docs/IMPROVEMENT_PLAN_2026-10.md item 1).

Revision ID: 0082_inventory_supplier
Revises: 0081_product_delete_cascade
Create Date: 2026-10-21

Free text, as the client writes it (catalogue column "Supplier" or typed on the product page); blank = not set.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0082_inventory_supplier"
down_revision: Union[str, None] = "0081_product_delete_cascade"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_inventory", sa.Column("supplier", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("product_inventory", "supplier")
