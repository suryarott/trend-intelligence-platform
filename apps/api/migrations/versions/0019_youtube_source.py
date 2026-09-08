"""YouTube source row — the new engine source added alongside
apps/ingestion-engine's youtube.py connector.

Revision ID: 0019_youtube_source
Revises: 0018_amazon_tiktok_sources
Create Date: 2026-09-08

Same shape as migration 0018's amazon/tiktok rows: a trend_sources entry
so the admin Source Mgmt screen (§27.21) and the ingestion overview have
something to read/toggle from day one, `status='STUB'`/`enabled=false`
until the operator's own Google Cloud API key (apps/ingestion-engine/.env)
actually turns it on. Unlike amazon/tiktok's `legal_basis`, this one is
worth reading in full — it's the one source in this migration series
that's genuinely Tier 1 (docs/DATA_ACQUISITION_TIERS.md): Google's own
sanctioned API, not a vendor scraping the platform on our behalf.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0019_youtube_source"
down_revision: Union[str, None] = "0018_amazon_tiktok_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'youtube', 'social', 'STUB', false,
            'The official YouTube Data API v3 (videos.list, chart=mostPopular) — Google''s own '
            'sanctioned endpoint for trending-video data, not a scrape or a vendor intermediary '
            '(contrast amazon/tiktok above). Free quota is 10,000 units/day per Google Cloud '
            'project; this connector spends 1 unit/run. Ships disabled: requires '
            'YOUTUBE_CONNECTOR_ENABLED=true + YOUTUBE_API_KEY in apps/ingestion-engine/.env, the '
            'operator''s own free API key and own decision, the same pattern as every other '
            'source here.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'youtube'")
