"""products.price: what the client sells each product for.

Revision ID: 0046_product_price
Revises: 0045_scoring_rules_v3_1_draft
Create Date: 2026-10-04

The catalogue onboarding collects SKU, name, category, description, price,
stock, weekly sales, lead time and MOQ. Everything but price already had a
home (products / product_inventory). USD, no currency column yet.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0046_product_price"
down_revision: Union[str, None] = "0045_scoring_rules_v3_1_draft"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE products ADD COLUMN price numeric(10, 2)")


def downgrade() -> None:
    op.execute("ALTER TABLE products DROP COLUMN price")
