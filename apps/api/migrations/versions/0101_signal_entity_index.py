"""An index for reading the product scraper's signals by the listing they are about (app/marketplace_momentum.py).

Revision ID: 0101_signal_entity_index
Revises: 0100_scrape_search_source
Create Date: 2026-11-22

The scraper's daily signals (rank climbs, new chart entries, review velocity, ...) reach raw_signals with external_id
`signal:<metric>:<entity_type>:<entity_id>:...` and their numbers in metrics. Product Detail and opportunity scoring read them by
metrics->>'entity_id' (a product's ASIN); without an index that is a scan of every raw signal. Partial: only signal rows, which is
also the predicate the query repeats literally (marketplace_momentum.SIGNAL_ROWS).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0101_signal_entity_index"
down_revision: Union[str, None] = "0100_scrape_search_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_raw_signals_signal_entity", "raw_signals", [sa.text("(metrics->>'entity_id')")],
                    postgresql_where=sa.text("external_id LIKE 'signal:%'"))


def downgrade() -> None:
    op.drop_index("ix_raw_signals_signal_entity", table_name="raw_signals")
