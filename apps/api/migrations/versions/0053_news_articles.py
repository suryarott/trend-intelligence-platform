"""news_articles: e-commerce headlines from publishers' own RSS feeds.

Revision ID: 0053_news_articles
Revises: 0052_competitor_pricing
Create Date: 2026-10-04

The ingestion engine reads a short list of publishers' public RSS feeds
(apps/ingestion-engine/app/connectors/news_rss.py) and stores, per article, only
what a feed is published for: the headline, a short excerpt (~200 characters), the
link and the date. The client page shows those and links out to the publisher.

Public news is not client data, so this table is global (no RLS), like
keyword_market_trends. Which articles mention a client's own products is worked
out when the page is read (apps/api/app/routers/news.py), so nothing here is per client.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0053_news_articles"
down_revision: Union[str, None] = "0052_competitor_pricing"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INGESTION_ROLE = "app_ingestion"


def upgrade() -> None:
    op.create_table(
        "news_articles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("source", sa.String, nullable=False),  # the publisher's name, e.g. "Retail Dive"
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("url", sa.Text, nullable=False, unique=True),
        sa.Column("summary", sa.Text, nullable=True),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_news_articles_published_at", "news_articles", ["published_at"])
    op.execute(f"GRANT SELECT, INSERT ON news_articles TO {INGESTION_ROLE}")
    op.execute("GRANT SELECT ON news_articles TO app_user, app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON news_articles FROM app_user, app_admin")
    op.execute(f"REVOKE SELECT, INSERT ON news_articles FROM {INGESTION_ROLE}")
    op.drop_index("ix_news_articles_published_at", table_name="news_articles")
    op.drop_table("news_articles")
