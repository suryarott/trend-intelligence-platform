"""collector_industries: which industries the clients chose, for the collectors.

Revision ID: 0069_collector_industries
Revises: 0068_amazon_bestseller_snapshots
Create Date: 2026-10-14

The Amazon Best Sellers collector (apps/ingestion-engine app/connectors/amazon_bestsellers.py) reads one chart per industry. Reading all 22
costs about $2 a week of a $19 Apify month, so it reads only the charts of industries some active client chose. The collectors may not read
client data, so apps/api publishes the bare industry names here (app/tasks/client_keywords.py), like collector_seed_keywords (0051): no
organisation id, so nothing says which client chose what.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0069_collector_industries"
down_revision: Union[str, None] = "0068_amazon_bestseller_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "collector_industries",
        sa.Column("industry", sa.String, primary_key=True),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON collector_industries TO app_user")
    op.execute("GRANT SELECT ON collector_industries TO app_ingestion, app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON collector_industries FROM app_ingestion, app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON collector_industries FROM app_user")
    op.drop_table("collector_industries")
