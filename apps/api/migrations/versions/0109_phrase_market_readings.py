"""Phrase market readings: one row per search phrase, marketplace and day, worked out from that day's top 20 search results.

Revision ID: 0109_phrase_market_readings
Revises: 0108_product_flipkart_fsn
Create Date: 2026-12-04

Written daily by app/tasks/market_readings.py from amazon_listing_snapshots (Amazon, with "bought past month") and
marketplace_listing_snapshots (Flipkart, Ajio, Walmart, ...). The market stage of a trend is read from these rows instead of
re-scanning the raw snapshots. Market data shared by every client: no organisation id, no row-level security.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0109_phrase_market_readings"
down_revision: Union[str, None] = "0108_product_flipkart_fsn"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "phrase_market_readings",
        sa.Column("marketplace", sa.String(40), primary_key=True),  # amazon, flipkart, ajio, walmart, ...
        sa.Column("phrase", sa.String(200), primary_key=True),
        sa.Column("captured_on", sa.Date, primary_key=True),
        sa.Column("listings", sa.Integer, nullable=False),  # results read on page 1 (top 20)
        sa.Column("demand", sa.Integer, nullable=True),  # Amazon only: sum of "bought past month", when most results show it
        sa.Column("median_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("discount_share", sa.Float, nullable=True),  # share on discount among results that show a list price or deal
        sa.Column("churn_7d", sa.Float, nullable=True),  # share of page 1 that was not on page 1 seven days before
        sa.Column("price_change_7d", sa.Float, nullable=True),  # median price change of the same products over seven days
        sa.Column("review_gain_per_day", sa.Float, nullable=True),  # median reviews (ratings) gained a day by the same products
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("listings > 0 AND (churn_7d IS NULL OR churn_7d BETWEEN 0 AND 1)", name="ck_phrase_market_readings_values"),
    )
    op.create_index("ix_phrase_market_readings_phrase_day", "phrase_market_readings", ["phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT, UPDATE ON phrase_market_readings TO app_user")
    op.execute("GRANT SELECT ON phrase_market_readings TO app_admin")


def downgrade() -> None:
    op.drop_index("ix_phrase_market_readings_phrase_day", table_name="phrase_market_readings")
    op.drop_table("phrase_market_readings")
