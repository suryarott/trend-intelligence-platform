"""Competitor discounts (Deals page, phase 1): Amazon's deal labels on each listing, and price_events kind competitor_discount.

Revision ID: 0078_competitor_discounts
Revises: 0077_drop_upside_costs
Create Date: 2026-10-15

amazon_listing_snapshots.special_offers   the deal labels Amazon shows on a search result ("You pay $109.99 with coupon", "Save 7%",
                                          "Exclusive Prime price"), as DataForSEO returns them; they were dropped before.
price_events kind competitor_discount     a competitor offer on Google Shopping marked down from a "was" price, or cut since the last
                                          reading (app/deals.py).
The Google Shopping "was" price needs no column: it is kept inside merchant_search_prices.offers (JSONB) as was_price.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0078_competitor_discounts"
down_revision: Union[str, None] = "0077_drop_upside_costs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_KINDS = "('undercut', 'market_moved', 'cheapest_gone', 'market_lost', 'competitor_out_of_stock')"
NEW_KINDS = "('undercut', 'market_moved', 'cheapest_gone', 'market_lost', 'competitor_out_of_stock', 'competitor_discount')"


def upgrade() -> None:
    op.add_column("amazon_listing_snapshots", sa.Column("special_offers", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"))
    op.drop_constraint("ck_price_events_kind", "price_events")
    op.create_check_constraint("ck_price_events_kind", "price_events", f"kind IN {NEW_KINDS}")


def downgrade() -> None:
    op.execute("DELETE FROM price_events WHERE kind = 'competitor_discount'")
    op.drop_constraint("ck_price_events_kind", "price_events")
    op.create_check_constraint("ck_price_events_kind", "price_events", f"kind IN {OLD_KINDS}")
    op.drop_column("amazon_listing_snapshots", "special_offers")
