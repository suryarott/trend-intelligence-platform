"""keyword_market_trends: the Google Trends reading per product keyword, and the
scoring parameters that use it (on the v3.1 DRAFT only).

Revision ID: 0050_keyword_market_trends
Revises: 0049_organization_industries
Create Date: 2026-10-04

A keyword's Google Trends curve is not any client's data, so, like
keyword_search_volume, this table is global (no RLS): two clients selling
"creatine powder" share one reading and one paid call. The forecasting engine
writes it weekly (app/jobs/market_trend_refresh.py); the API only reads it.

  score      0-100, 50 = flat; from 4-week and 12-week momentum and the change
             since the same weeks last year (market_trend.py in the engine)
  series     the weekly interest curve, for the product page chart
  status     ok | no_data (Google reports too little interest) | failed

The v3.1 draft gains two groups that are ignored by every published version:
  opportunity.market_trend_weight           +-20% on the opportunity score
  purchase_recommendation.market_trend      restock uplift x (1 + weight*(score-50)/50),
                                            clamped, only from fresh readings
Nothing changes until an admin publishes v3.1 (BR-018); only an inactive draft is
touched.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0050_keyword_market_trends"
down_revision: Union[str, None] = "0049_organization_industries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PURCHASE_MARKET_TREND = {"weight": 0.5, "min_multiplier": 0.8, "max_multiplier": 1.5, "max_age_days": 21}


def upgrade() -> None:
    op.create_table(
        "keyword_market_trends",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("keyword", sa.String, nullable=False, unique=True),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("source", sa.String, nullable=True),
        sa.Column("score", sa.Numeric(5, 1), nullable=True),
        sa.Column("direction", sa.String, nullable=True),
        sa.Column("metrics", postgresql.JSONB, nullable=True),
        sa.Column("series", postgresql.JSONB, nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("fetched_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON keyword_market_trends TO app_forecasting")
    op.execute("GRANT SELECT ON keyword_market_trends TO app_user, app_admin")

    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = jsonb_set(jsonb_set(params_json, "
        "'{opportunity,market_trend_weight}', '0.2'), "
        "'{purchase_recommendation,market_trend}', CAST(:pm AS jsonb)) "
        "WHERE version = 'v3.1' AND active = false"
    ).bindparams(pm=json.dumps(PURCHASE_MARKET_TREND)))


def downgrade() -> None:
    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = (params_json #- '{opportunity,market_trend_weight}') "
        "#- '{purchase_recommendation,market_trend}' WHERE version = 'v3.1' AND active = false"
    ))
    op.execute("REVOKE SELECT ON keyword_market_trends FROM app_user, app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON keyword_market_trends FROM app_forecasting")
    op.drop_table("keyword_market_trends")
