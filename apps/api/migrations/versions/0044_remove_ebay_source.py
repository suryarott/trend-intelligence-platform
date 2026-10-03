"""Remove the eBay source from Admin -> Sources.

Revision ID: 0044_remove_ebay_source
Revises: 0043_remove_unused_sources
Create Date: 2026-10-03

We have no eBay developer account, so the collector was deleted from
apps/ingestion-engine the same day. Same plain delete as migration 0043.
Not restored on downgrade; re-run migration 0021's eBay insert if the
collector is ever brought back from git history.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0044_remove_ebay_source"
down_revision: Union[str, None] = "0043_remove_unused_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM trend_sources WHERE name = 'ebay'"))


def downgrade() -> None:
    pass
