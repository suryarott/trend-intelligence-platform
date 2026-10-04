"""collector_seed_keywords: what the clients' catalogues ask the collectors to search.

Revision ID: 0051_collector_seed_keywords
Revises: 0050_keyword_market_trends
Create Date: 2026-10-04

The collectors (apps/ingestion-engine) searched fixed lists, so a client who adds
"cricket bat" saw nothing about cricket bats. They are not allowed to read client
data, so apps/api publishes just the generic search phrases of every client's
products (and their industry's market ideas) into this platform-wide table and the
collectors read it. No organisation id is stored: it is a pool of public product
terms, so one client's catalogue is not exposed to another or to the collectors.

  rank   0 = a client's own product, 1 = a market idea; lower is searched first
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0051_collector_seed_keywords"
down_revision: Union[str, None] = "0050_keyword_market_trends"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "collector_seed_keywords",
        sa.Column("keyword", sa.String, primary_key=True),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON collector_seed_keywords TO app_user")
    op.execute("GRANT SELECT ON collector_seed_keywords TO app_ingestion, app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON collector_seed_keywords FROM app_ingestion, app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON collector_seed_keywords FROM app_user")
    op.drop_table("collector_seed_keywords")
