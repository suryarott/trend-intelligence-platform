"""Remove the sources nothing collects any more from Admin -> Sources.

Revision ID: 0122_remove_dead_sources
Revises: 0121_scraper_feed_facts
Create Date: 2026-12-25

Their code was deleted the same day: Reddit, X, Pinterest and Threads posts through Apify (no server had collected them since October;
Pinterest Trends, `scrape_pinterest_trends`, stays) and the two hand-written seed lists (switched off on both servers). Same
delete-the-rows pattern as migration 0043: rows are keyed by name and nothing references them. Signals already collected are kept.

The table meta_top_ads (0121) is left in place, empty: the scraper never got a top ad, and nothing writes or reads it now.

Not restored on downgrade: each row carried a long legal_basis text (see 0013, 0033, 0034).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0122_remove_dead_sources"
down_revision: Union[str, None] = "0121_scraper_feed_facts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REMOVED = ["apify_reddit", "apify_x", "apify_pinterest", "apify_threads", "seed_list_editorial", "seed_list_industry_newsletter"]


def upgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM trend_sources WHERE name = ANY(:names)"), {"names": REMOVED})


def downgrade() -> None:
    pass
