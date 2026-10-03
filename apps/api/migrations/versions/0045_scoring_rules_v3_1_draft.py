"""scoring_rules v3.1 (pilot baseline) as an inactive draft.

Revision ID: 0045_scoring_rules_v3_1_draft
Revises: 0044_remove_ebay_source
Create Date: 2026-10-04

v3.1 is v3's weights and thresholds, unchanged, plus a new "calibration"
group (the pilot knobs that used to be hard-coded in app/tasks/relevance.py
and opportunity.py):

  max_expected_sources 5 -> 3   distinct sources that count as fully
                                confirmed (we run 3 kinds of source)
  signal_recency_days 14 -> 21  a trend's newest signal fades to 0 over this
  velocity_reference 5          unchanged: signals/day that count as 1.0
  persistence_days 90           unchanged: days that count as fully persistent

Inserted INACTIVE. Scoring does not change until an admin opens Admin ->
Scoring Rules, runs Simulate on v3.1 and publishes it (BR-018). Rule
versions without a "calibration" group keep scoring exactly as before.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0045_scoring_rules_v3_1_draft"
down_revision: Union[str, None] = "0044_remove_ebay_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CALIBRATION = {
    "calibration": {
        "velocity_reference": 5,
        "persistence_days": 90,
        "max_expected_sources": 3,
        "signal_recency_days": 21,
    }
}


def upgrade() -> None:
    op.execute(
        sa.text(
            "INSERT INTO scoring_rules (version, params_json, active) "
            "SELECT 'v3.1', params_json || CAST(:calibration AS jsonb), false FROM scoring_rules WHERE version = 'v3' "
            "AND NOT EXISTS (SELECT 1 FROM scoring_rules WHERE version = 'v3.1')"
        ).bindparams(calibration=json.dumps(CALIBRATION))
    )


def downgrade() -> None:
    op.execute("DELETE FROM scoring_rules WHERE version = 'v3.1' AND active = false")
