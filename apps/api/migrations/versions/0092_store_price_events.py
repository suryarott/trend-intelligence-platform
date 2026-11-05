"""Competitor-store readings in price and stock events (Firecrawl phase 2, app/competitor_stores.py).

Revision ID: 0092_store_price_events
Revises: 0091_firecrawl_stores
Create Date: 2026-10-26

competitor_stock_checks.source: which source answered a stock lookup. 'dataforseo' (product_info, paid, every row so far) or
'firecrawl' (the listing's seller is an approved competitor store whose product page the store collector already read: no paid call).
url: the seller's own product page when known (Firecrawl rows).

price_events kinds: competitor_price_drop (a matched store product's price fell by COMPETITOR_STORE_PRICE_DROP_PCT or more between two
reads), competitor_back_in_stock, and new_competitor_product (a product new at a store, matching one of the client's products). A store
event has no Google Shopping reading: its reading_id is a uuid5 of the store reading (domain, product key, day), so the unique
(product, kind, reading) rule still keeps one event per reading.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0092_store_price_events"
down_revision: Union[str, None] = "0091_firecrawl_stores"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_KINDS = "('undercut', 'market_moved', 'cheapest_gone', 'market_lost', 'competitor_out_of_stock', 'competitor_discount')"
NEW_KINDS = ("('undercut', 'market_moved', 'cheapest_gone', 'market_lost', 'competitor_out_of_stock', 'competitor_discount', "
             "'competitor_price_drop', 'competitor_back_in_stock', 'new_competitor_product')")


def upgrade() -> None:
    op.add_column("competitor_stock_checks", sa.Column("source", sa.String, nullable=False, server_default="dataforseo"))
    op.add_column("competitor_stock_checks", sa.Column("url", sa.Text, nullable=True))
    op.create_check_constraint("ck_competitor_stock_checks_source", "competitor_stock_checks", "source IN ('dataforseo', 'firecrawl')")
    op.drop_constraint("ck_price_events_kind", "price_events")
    op.create_check_constraint("ck_price_events_kind", "price_events", f"kind IN {NEW_KINDS}")


def downgrade() -> None:
    op.execute("DELETE FROM price_events WHERE kind IN ('competitor_price_drop', 'competitor_back_in_stock', 'new_competitor_product')")
    op.drop_constraint("ck_price_events_kind", "price_events")
    op.create_check_constraint("ck_price_events_kind", "price_events", f"kind IN {OLD_KINDS}")
    op.drop_constraint("ck_competitor_stock_checks_source", "competitor_stock_checks")
    op.drop_column("competitor_stock_checks", "url")
    op.drop_column("competitor_stock_checks", "source")
