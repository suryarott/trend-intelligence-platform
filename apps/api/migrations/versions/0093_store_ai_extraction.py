"""AI extraction for competitor stores without structured prices (Firecrawl phase 3, apps/ingestion-engine app/connectors/store_catalog.py).

Revision ID: 0093_store_ai_extraction
Revises: 0092_store_price_events
Create Date: 2026-10-26

collector_scrape_targets.use_llm: an admin's choice, like allow_stealth, so the engine role gets no UPDATE on it. A flagged store's product
pages are read by Firecrawl's AI extraction (the JSON format, 5 credits a page by Firecrawl's billing page) instead of a plain scrape, for
stores whose pages carry no JSON-LD or OpenGraph price (the 2026-10-25 probe: crutchfield.com). The engine also needs
FIRECRAWL_LLM_PAGES_PER_DAY above 0, which is 0 by default.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0093_store_ai_extraction"
down_revision: Union[str, None] = "0092_store_price_events"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("collector_scrape_targets", sa.Column("use_llm", sa.Boolean, nullable=False, server_default="false"))


def downgrade() -> None:
    op.drop_column("collector_scrape_targets", "use_llm")
