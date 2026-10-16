"""keyword_dynamics: the secondary keywords around each client phrase, on Google and on Amazon, with volume, change, intent and clicks.

Revision ID: 0080_keyword_dynamics
Revises: 0079_listing_images
Create Date: 2026-10-16

Written weekly by the forecasting engine (app/jobs/keyword_dynamics_refresh.py), read by apps/api (GET /keywords). One row per capture,
phrase, marketplace and keyword. Public market data (a keyword's volume is nobody's data): no organization_id, no RLS; the API only
shows a client the rows for its own phrases.

  marketplace     google: DataForSEO Labs keyword_suggestions; amazon: DataForSEO Labs Amazon related_keywords
  monthly         Google's last 12 monthly volumes, oldest first (Amazon gives only the current volume)
  change_3m_pct   Google's own 3-month change; Amazon's change is worked out from the capture before
  clicks          clicks on Bing search ads for the keyword last month (Bing's own figures, DataForSEO keyword_performance):
                  the only per-keyword click count any source offers; no source has organic or Amazon product clicks
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0080_keyword_dynamics"
down_revision: Union[str, None] = "0079_listing_images"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "keyword_dynamics",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("marketplace", sa.String, nullable=False),
        sa.Column("keyword", sa.String, nullable=False),
        sa.Column("search_volume", sa.Integer, nullable=True),
        sa.Column("monthly", postgresql.JSONB, nullable=True),
        sa.Column("change_3m_pct", sa.Numeric, nullable=True),
        sa.Column("intent", sa.String, nullable=True),
        sa.Column("difficulty", sa.Integer, nullable=True),
        sa.Column("cpc", sa.Numeric(10, 2), nullable=True),
        sa.Column("clicks", sa.Integer, nullable=True),
        sa.Column("impressions", sa.Integer, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("marketplace IN ('google', 'amazon')", name="ck_keyword_dynamics_marketplace"),
        sa.UniqueConstraint("captured_on", "phrase", "marketplace", "keyword", name="uq_keyword_dynamics_capture"),
    )
    op.create_index("ix_keyword_dynamics_phrase", "keyword_dynamics", ["phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT, DELETE ON keyword_dynamics TO app_forecasting")
    op.execute("GRANT SELECT ON keyword_dynamics TO app_user, app_admin")
    op.execute("GRANT SELECT ON collector_seed_keywords TO app_forecasting")  # the phrases to read: clients' products and market ideas


def downgrade() -> None:
    op.execute("REVOKE SELECT ON collector_seed_keywords FROM app_forecasting")
    op.drop_table("keyword_dynamics")
