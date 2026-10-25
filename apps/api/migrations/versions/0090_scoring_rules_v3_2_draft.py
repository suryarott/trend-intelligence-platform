"""scoring_rules v3.2 as an inactive draft: restock quantities from the forecast's shape, and safety stock from its uncertainty.

Revision ID: 0090_scoring_rules_v3_2_draft
Revises: 0089_stock_warning_kinds
Create Date: 2026-10-25

v3.2 is v3.1 plus two switches under purchase_recommendation (app/tasks/purchase_recommendation.py):

  forecast_shape: true    when the rate comes from the client's sales and the forecast is ready, the demand an order must cover
                          is the forecast's own weeks added up over lead time + the cover window (the forecast running past its
                          usual 12 weeks when that is longer), not one flat weekly rate times the weeks: a seasonal ramp or a
                          slide the forecast sees is in the quantity
  service_level: 0.95     safety stock for that service level from the forecast's own range (its 10th to 90th percentile)
                          over the lead time, instead of a fixed number of days of sales; products without a ready forecast
                          keep the days

Inserted INACTIVE (BR-018): quantities change only when an admin publishes it, after comparing v3.1 and v3.2 on the Scorecard's
per-version split. Built from whatever v3.1 holds now, so it carries every v3.1 setting.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0090_scoring_rules_v3_2_draft"
down_revision: Union[str, None] = "0089_stock_warning_kinds"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADDED = {"forecast_shape": True, "service_level": 0.95}


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO scoring_rules (version, params_json, active) "
            "SELECT 'v3.2', jsonb_set(params_json, '{purchase_recommendation}', (params_json -> 'purchase_recommendation') || CAST(:added AS jsonb)), false "
            "FROM scoring_rules WHERE version = 'v3.1' AND NOT EXISTS (SELECT 1 FROM scoring_rules WHERE version = 'v3.2')"
        ).bindparams(added=json.dumps(ADDED))
    )


def downgrade() -> None:
    op.execute("DELETE FROM scoring_rules WHERE version = 'v3.2' AND active = false")
