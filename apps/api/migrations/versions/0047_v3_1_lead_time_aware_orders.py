"""scoring_rules v3.1: make the restock quantity cover the supplier lead time.

Revision ID: 0047_v3_1_lead_time_aware_orders
Revises: 0046_product_price
Create Date: 2026-10-04

Adds purchase_recommendation.lead_time_aware = true to the v3.1 DRAFT. With it,
recommended_qty = sales over (lead time + cover window) + safety - stock, so an
order placed today still covers what sells before it arrives. v3 (active) has no
flag and keeps the old maths until an admin publishes v3.1 (BR-018). Only a
still-inactive draft is touched; published versions are immutable.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0047_v3_1_lead_time_aware_orders"
down_revision: Union[str, None] = "0046_product_price"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = jsonb_set(params_json, '{purchase_recommendation,lead_time_aware}', 'true') "
        "WHERE version = 'v3.1' AND active = false"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = params_json #- '{purchase_recommendation,lead_time_aware}' "
        "WHERE version = 'v3.1' AND active = false"
    ))
