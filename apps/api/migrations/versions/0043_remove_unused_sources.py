"""Remove the sources we are not using from Admin -> Sources.

Revision ID: 0043_remove_unused_sources
Revises: 0042_ingestion_job_runs
Create Date: 2026-10-03

Their collectors were deleted from apps/ingestion-engine the same day:
reddit (official API access was rejected), youtube (Data API; a generic
"most popular" chart, not e-commerce data), keyword_planner (stuck at
Google Test access; DataForSEO sells the same data), etsy, slack (our own
workspace only; we have none) and the apify facebook/snapchat platforms
(public pages/usernames only, no trend discovery). Same delete-the-rows
pattern as migration 0021 (amazon/tiktok). Rows are keyed by name and
nothing references them, so this is a plain delete.

Not restored on downgrade: each row carried a long legal_basis text. Re-run
the original migrations' inserts (0019, 0020, 0021, 0033-0035) if a
collector is ever brought back from git history.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0043_remove_unused_sources"
down_revision: Union[str, None] = "0042_ingestion_job_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

REMOVED = ["reddit", "youtube", "keyword_planner", "etsy", "slack", "apify_facebook", "apify_snapchat"]


def upgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM trend_sources WHERE name = ANY(:names)"), {"names": REMOVED})


def downgrade() -> None:
    pass
