"""What one unit of a product costs the client, so the Buy List can say what each order costs and what the stock on hand is worth.

Revision ID: 0088_inventory_unit_cost
Revises: 0087_ledger_soundness
Create Date: 2026-10-25

In the client's own currency (organizations.currency), as they buy it: catalogue column "Unit Cost" (also "Cost", "Cost Price",
"Landed Cost", "Purchase Price", "COGS") or typed on the product page; blank = not known, and values that need it say so.
Not the selling price (products.price).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0088_inventory_unit_cost"
down_revision: Union[str, None] = "0087_ledger_soundness"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("product_inventory", sa.Column("unit_cost", sa.Numeric(12, 2), nullable=True))
    op.create_check_constraint("ck_product_inventory_unit_cost", "product_inventory", "unit_cost IS NULL OR unit_cost >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_product_inventory_unit_cost", "product_inventory", type_="check")
    op.drop_column("product_inventory", "unit_cost")
