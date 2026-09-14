"""DataForSEO Keywords source row — the new engine source added alongside
apps/ingestion-engine's dataforseo_keywords.py connector.

Revision ID: 0022_dataforseo_keywords_source
Revises: 0021_ebay_etsy_sources
Create Date: 2026-09-14

Same shape as migrations 0019/0020's rows: a trend_sources entry so the
admin Source Mgmt screen has something to read/toggle from day one,
`status='STUB'`/`enabled=false` until the operator's own DataForSEO
account credentials (apps/ingestion-engine/.env) actually turn it on.
Unlike every other Tier 1 source here, this one is a *paid* reseller —
see dataforseo_keywords.py's own docstring and docs/DATA_ACQUISITION_
TIERS.md's 2026-09-14 entry for the full reasoning on why it's still
genuinely Tier-1-equivalent (a real Google Ads API relationship on
DataForSEO's end, confirmed against their own docs) rather than a scrape.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0022_dataforseo_keywords_source"
down_revision: Union[str, None] = "0021_ebay_etsy_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'dataforseo_keywords', 'search', 'STUB', false,
            'A paid reseller (DataForSEO, keywords_data/google_ads/search_volume) of Google Ads API '
            'search-volume data — confirmed directly against DataForSEO''s own docs that they use the '
            'official Google Ads API as their data source, not scraping or estimation. Added as a '
            'parallel/stopgap route to the same kind of data keyword_planner already provides, while '
            'our own Google Ads API access remains stuck at Test level. Real (small) dollar cost per '
            'call, not a free quota. Ships disabled: requires DATAFORSEO_CONNECTOR_ENABLED=true plus '
            'DATAFORSEO_LOGIN/DATAFORSEO_PASSWORD in apps/ingestion-engine/.env, the operator''s own '
            'account and own decision, the same pattern as every other source here.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'dataforseo_keywords'")
