"""market_product_phrases: a short generic search phrase for each Best Sellers chart product (app/tasks/market_phrases.py).

Revision ID: 0076_market_product_phrases
Revises: 0075_competitor_stock
Create Date: 2026-10-14

A chart product is not found under any client phrase, so its virality could not be measured. The AI names each one with 2-3 words
("velvet hangers", "sheet set"); the hashtag counter (apps/ingestion-engine) and the Google weekly-interest refresh
(apps/forecasting-engine) read these phrases after the clients' own, and phrase_virality scores them. Public data, no organisation id.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0076_market_product_phrases"
down_revision: Union[str, None] = "0075_competitor_stock"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "market_product_phrases",
        sa.Column("asin", sa.String, primary_key=True),
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_on", sa.Date, nullable=False),  # the newest chart snapshot it was on; gone after 30 days off the charts
    )
    op.create_index("ix_market_product_phrases_phrase", "market_product_phrases", ["phrase"])
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON market_product_phrases TO app_user")
    op.execute("GRANT SELECT ON market_product_phrases TO app_ingestion, app_forecasting, app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON market_product_phrases FROM app_ingestion, app_forecasting, app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON market_product_phrases FROM app_user")
    op.drop_table("market_product_phrases")
