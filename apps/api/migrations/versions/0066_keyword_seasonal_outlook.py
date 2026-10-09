"""keyword_seasonal_outlook: the seasonal read per search keyword.

Revision ID: 0066_keyword_seasonal_outlook
Revises: 0065_price_events
Create Date: 2026-10-09

"In each of the last two years this stretch of the year rose (or fell) by at least X%." Derived numbers only; the monthly search series the
read comes from is never stored here (it stays in the S3 raw archive). Like keyword_search_volume the table is global (no RLS): a keyword's
seasonality is nobody's data. The forecasting engine writes it (app/seasonal_outlook.py); the API only reads it.

  signal             ramp | dip | none | insufficient (then `note` says why)
  as_of              first day of the newest month the read is based on
  last_year_pct      change of the 3-month average over the same stretch last year
  two_years_ago_pct  and the year before
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0066_keyword_seasonal_outlook"
down_revision: Union[str, None] = "0065_price_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "keyword_seasonal_outlook",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("keyword", sa.String, nullable=False, unique=True),
        sa.Column("signal", sa.String, nullable=False),
        sa.Column("as_of", sa.Date, nullable=True),
        sa.Column("searches_3m", sa.Integer, nullable=True),
        sa.Column("last_year_pct", sa.Numeric, nullable=True),
        sa.Column("two_years_ago_pct", sa.Numeric, nullable=True),
        sa.Column("months_of_history", sa.SmallInteger, nullable=True),
        sa.Column("note", sa.String, nullable=True),
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("signal IN ('ramp', 'dip', 'none', 'insufficient')", name="ck_keyword_seasonal_outlook_signal"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON keyword_seasonal_outlook TO app_forecasting")
    op.execute("GRANT SELECT ON keyword_seasonal_outlook TO app_user, app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON keyword_seasonal_outlook FROM app_user, app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON keyword_seasonal_outlook FROM app_forecasting")
    op.drop_table("keyword_seasonal_outlook")
