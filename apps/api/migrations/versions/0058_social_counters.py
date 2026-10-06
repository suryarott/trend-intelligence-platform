"""social_hashtag_counters + tiktok_trending_hashtags: weekly snapshots of public social numbers.

Revision ID: 0058_social_counters
Revises: 0057_outcome_ledger
Create Date: 2026-10-05

The Apify probe of 2026-10-04 (docs/APIFY_PROBE_2026-10.md) found that daily top-posts pulls cannot
show a trend, while hashtag counters can: total posts (Instagram) and total posts and views (TikTok)
per hashtag are deterministic, so the change between two weekly snapshots is a real growth figure. The
ingestion engine (app/connectors/apify_counters.py) takes one snapshot a week and these tables are the
history a take-off model will later learn from. Public numbers, not client data: no RLS.

  social_hashtag_counters   one row per platform, hashtag and day; the series is the growth
  tiktok_trending_hashtags  TikTok Creative Center's trending list per industry (rank, momentum,
                            stage, 7-day curve). Mostly seasonal and event tags: a category mood.
                            industry_id '' = the all-industries list.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0058_social_counters"
down_revision: Union[str, None] = "0057_outcome_ledger"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"


def upgrade() -> None:
    op.create_table(
        "social_hashtag_counters",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("platform", sa.String, nullable=False),  # instagram | tiktok
        sa.Column("hashtag", sa.String, nullable=False),  # lowercase, no '#'
        sa.Column("posts_total", sa.BigInteger, nullable=True),
        sa.Column("views_total", sa.BigInteger, nullable=True),  # TikTok only
        sa.Column("related", postgresql.JSONB, nullable=True),  # Instagram's related hashtags: [{hashtag, posts}]
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("collector_run_id", sa.String, nullable=True),
        sa.UniqueConstraint("platform", "hashtag", "captured_on", name="uq_social_counters_platform_hashtag_day"),
    )
    op.create_table(
        "tiktok_trending_hashtags",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("country", sa.String, nullable=False),
        sa.Column("period_days", sa.Integer, nullable=False),
        sa.Column("industry_id", sa.String, nullable=False, server_default=""),
        sa.Column("rank", sa.Integer, nullable=True),
        sa.Column("hashtag", sa.String, nullable=False),
        sa.Column("hashtag_id", sa.String, nullable=True),
        sa.Column("posts", sa.BigInteger, nullable=True),
        sa.Column("views", sa.BigInteger, nullable=True),
        sa.Column("momentum", sa.Numeric(8, 2), nullable=True),
        sa.Column("trend_stage", sa.String, nullable=True),  # rising | breakout | fading
        sa.Column("volatility", sa.Numeric(8, 2), nullable=True),
        sa.Column("curve", postgresql.JSONB, nullable=True),  # daily popularity over the period: [{timestamp, value}]
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("collector_run_id", sa.String, nullable=True),
        sa.UniqueConstraint("captured_on", "country", "period_days", "industry_id", "hashtag", name="uq_tiktok_trending_day_slice_hashtag"),
    )
    for table in ("social_hashtag_counters", "tiktok_trending_hashtags"):
        op.execute(f"GRANT SELECT, INSERT ON {table} TO {INGESTION_ROLE}")
        op.execute(f"GRANT SELECT ON {table} TO app_user, app_admin, app_forecasting")


def downgrade() -> None:
    for table in ("tiktok_trending_hashtags", "social_hashtag_counters"):
        op.execute(f"REVOKE SELECT ON {table} FROM app_user, app_admin, app_forecasting")
        op.execute(f"REVOKE SELECT, INSERT ON {table} FROM {INGESTION_ROLE}")
        op.drop_table(table)
