"""The Admin switch for the Flipkart collector (apps/ingestion-engine app/connectors/flipkart.py), seeded OFF.

Revision ID: 0095_flipkart_switch
Revises: 0094_marketplace_listings
Create Date: 2026-10-28

The collector writes Flipkart category listings into marketplace_listing_snapshots (migration 0094). It also needs FLIPKART_COLLECTOR_ENABLED in the
engine's environment and an India server (MARKET=IN).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0095_flipkart_switch"
down_revision: Union[str, None] = "0094_marketplace_listings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('flipkart', false) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'flipkart'")
