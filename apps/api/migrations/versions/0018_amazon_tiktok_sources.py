"""Amazon + TikTok source rows — the two new engine sources added
alongside apps/ingestion-engine's amazon.py/tiktok.py connectors.

Revision ID: 0018_amazon_tiktok_sources
Revises: 0017_ingestion_engine
Create Date: 2026-09-07

Same shape as migration 0017's own web_scraping row: a trend_sources
entry so the admin Source Mgmt screen (§27.21, app/routers/admin_sources.py)
and the ingestion overview (app/routers/admin_ingestion.py) have something
to read/toggle from day one, `status='STUB'`/`enabled=false` until each
connector's own operator (a real omkar.cloud API key, set in
apps/ingestion-engine/.env) actually turns it on and staged_ingestion.py
observes a real pickup. Neither source is `ENGINE_SOURCES`-toggleable
before this migration runs — see app/ingestion/sources.py.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0018_amazon_tiktok_sources"
down_revision: Union[str, None] = "0017_ingestion_engine"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'amazon', 'marketplace', 'STUB', false,
            'omkarcloud''s hosted Amazon Scraper API (github.com/omkarcloud/amazon-scraper), '
            'not a scrape this platform runs itself — real marketplace search results (best-'
            'seller sort) via the operator''s own free-tier API key (200 requests/month as of '
            'writing). Ships disabled: requires AMAZON_CONNECTOR_ENABLED=true + '
            'AMAZON_SCRAPER_API_KEY in apps/ingestion-engine/.env, the operator''s own key and '
            'own decision to spend its quota, the same pattern as REDDIT_CONNECTOR_ENABLED.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'tiktok', 'social', 'STUB', false,
            'omkarcloud''s hosted TikTok Scraper API (github.com/omkarcloud/tiktok-scraper), '
            'not a scrape this platform runs itself — the public trending-videos feed via the '
            'operator''s own free-tier API key (100 requests/month as of writing, the tightest '
            'budget of any source here). Ships disabled: requires TIKTOK_CONNECTOR_ENABLED=true '
            '+ TIKTOK_SCRAPER_API_KEY in apps/ingestion-engine/.env, the operator''s own key and '
            'own decision to spend its quota, the same pattern as REDDIT_CONNECTOR_ENABLED.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name IN ('amazon', 'tiktok')")
