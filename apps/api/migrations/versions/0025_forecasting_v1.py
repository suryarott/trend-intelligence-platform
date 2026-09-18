"""Forecasting engine Sprint 12 — keyword_search_volume cache table +
forecast_rules v1.

Revision ID: 0025_forecasting_v1
Revises: 0024_forecasting_engine
Create Date: 2026-09-18

keyword_search_volume is platform-wide (no RLS), same reasoning as
category_demand_signals (migration 0024): a keyword's search volume is a
market fact, not any one org's data, and the whole point of caching it
here — keyed on the keyword text alone, not (org, keyword) — is that
every org selling "running shoes" shares one cached lookup instead of
paying DataForSEO once per org (docs/FORECASTING_ENGINE_PLAN.md §4's
"global keyword dedup, not per-org").

forecast_rules v1 is inserted here rather than left for an admin screen
to publish (that's Sprint 14) — same precedent as scoring_rules v2/v3
(migrations 0011/0023), both inserted by a migration before any admin
publish UI existed for them. Weights are a starting hypothesis
[ASSUMPTION], same caveat every other scoring formula in this codebase
carries — calibrate with pilot data, not treated as ground truth.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0025_forecasting_v1"
down_revision: Union[str, None] = "0024_forecasting_engine"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FORECASTING_ROLE = "app_forecasting"

# §3.2 of the plan doc's DemandSignal formula, plus the confidence gate
# (BR-004's exact threshold, 40 — reused rather than inventing a new
# number with no basis) and the routine external-market-adjustment cap
# purchase_recommendation.py's new blending step uses.
FORECAST_RULES_V1_PARAMS = {
    "demand_signal": {
        "opportunity_weight": 0.35,
        "search_volume_growth_weight": 0.25,
        "category_popularity_weight": 0.20,
        "lifecycle_weight": 0.20,
        "lifecycle_multiplier": {
            "EMERGING": 1.0,
            "ACCELERATING": 1.15,
            "PEAK": 0.9,
            "DECLINING": 0.6,
            "DORMANT": 0.4,
        },
    },
    "confidence_gate": 40,  # BR-004's own threshold, reused — §6 open item flagged this as needing its own decision; starting from the one number already established elsewhere in this codebase rather than a fresh guess.
    "purchase_recommendation_external_adjustment": {
        # purchase_recommendation.py blends search_volume_contribution +
        # category_contribution (the genuinely NEW information a
        # DemandSignal row adds beyond the opportunity score it already
        # reads) as a modest secondary multiplier — capped so it can
        # never dominate the existing internal-opportunity-driven uplift.
        "weight": 0.20,
        "min_multiplier": 0.85,
        "max_multiplier": 1.25,
    },
}


def upgrade() -> None:
    op.create_table(
        "keyword_search_volume",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("keyword", sa.String, nullable=False, unique=True),
        sa.Column("search_volume", sa.Integer, nullable=True),
        sa.Column("search_volume_growth_pct", sa.Numeric, nullable=True),
        sa.Column("source", sa.String, nullable=False, server_default="dataforseo_clickstream_bulk"),
        sa.Column("fetched_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )

    op.execute(
        f"GRANT SELECT, INSERT, UPDATE ON keyword_search_volume TO {FORECASTING_ROLE}"
    )

    op.execute(
        sa.text(
            "INSERT INTO forecast_rules (version, params_json, active, published_at) "
            "VALUES ('v1', CAST(:params AS jsonb), true, now())"
        ).bindparams(params=json.dumps(FORECAST_RULES_V1_PARAMS))
    )


def downgrade() -> None:
    op.execute("DELETE FROM forecast_rules WHERE version = 'v1'")
    op.execute(f"REVOKE SELECT, INSERT, UPDATE ON keyword_search_volume FROM {FORECASTING_ROLE}")
    op.drop_table("keyword_search_volume")
