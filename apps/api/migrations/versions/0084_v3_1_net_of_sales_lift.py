"""scoring_rules v3.1: don't count a demand lift twice when the restock rate comes from sales.

Revision ID: 0084_v3_1_net_of_sales_lift
Revises: 0083_organization_invites
Create Date: 2026-10-24

Adds purchase_recommendation.net_of_sales_lift = true to the v3.1 DRAFT. A weekly
rate taken from the client's sales already carries whatever lift a trend or a
search surge has caused so far; with the flag the uplift multiplier is divided by
that lift (never below 1.0), so the same demand is not counted twice
(app/tasks/purchase_recommendation.py::_lift_already_in_sales). v3 (active) has
no flag and keeps the old maths until an admin publishes v3.1 (BR-018). Only a
still-inactive draft is touched; published versions are immutable.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0084_v3_1_net_of_sales_lift"
down_revision: Union[str, None] = "0083_organization_invites"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = jsonb_set(params_json, '{purchase_recommendation,net_of_sales_lift}', 'true') "
        "WHERE version = 'v3.1' AND active = false"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = params_json #- '{purchase_recommendation,net_of_sales_lift}' "
        "WHERE version = 'v3.1' AND active = false"
    ))
