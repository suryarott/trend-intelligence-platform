"""Removes the amazon/tiktok trend_sources rows (migration 0018) and adds
ebay/etsy in their place.

Revision ID: 0021_ebay_etsy_sources
Revises: 0020_keyword_planner_source
Create Date: 2026-09-09

2026-09-09: apps/ingestion-engine dropped both the omkarcloud-hosted
amazon.py/tiktok.py connectors and the Botasaurus anti-detect fetch tier
in the same change — carrying a real Chrome binary and Botasaurus's own
dependency chain for one fetch tier, plus depending on a third-party
vendor scraping two platforms on our behalf (and, per this same day's
live TikTok check, a vendor whose backend can just be down with no
recourse), was more risk than this service wants to own. eBay/Etsy
replace amazon/tiktok's *role* (a real marketplace signal) with genuinely
official, sanctioned APIs instead — Tier 1, not vendor-mediated Tier 2
(docs/DATA_ACQUISITION_TIERS.md at the repo root). No amazon/tiktok data
ever reached raw_signals/products in this environment (both connectors
were only ever exercised via direct fetch_signals() calls during
development, never through the real insert path), so there's nothing to
migrate forward — a clean delete-and-replace.

NOTE: this migration was originally authored with revision id
"0021_ebay_etsy_replace_amazon_tiktok" (36 characters) and immediately
failed on a real `alembic upgrade` — `alembic_version.version_num` is
`varchar(32)` (Alembic's own default schema, not something this project
chose), so anything over 32 characters is a real, hard failure, not a
style nit. Renamed to fit, verified against a real Postgres run
afterward (see git history for the original file if it's ever useful to
compare).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0021_ebay_etsy_sources"
down_revision: Union[str, None] = "0020_keyword_planner_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name IN ('amazon', 'tiktok')")
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'ebay', 'marketplace', 'STUB', false,
            'The official eBay Browse API (item_summary/search), authenticated via OAuth2 '
            'client_credentials (app-only, no user login) — eBay''s own sanctioned endpoint, not a '
            'vendor scraping the platform on our behalf. Replaces the amazon source (removed above): '
            'a different marketplace, deliberately, rather than scraping Amazon directly ourselves '
            'now that this service has no anti-detect fetch tier. Ships disabled: requires '
            'EBAY_CONNECTOR_ENABLED=true plus EBAY_CLIENT_ID/EBAY_CLIENT_SECRET (free, instant '
            'self-service at developer.ebay.com) in apps/ingestion-engine/.env, the operator''s own '
            'keys and own decision, the same pattern as every other source here.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'etsy', 'marketplace', 'STUB', false,
            'The official Etsy Open API v3 (GET /application/listings/active), authenticated with a '
            'plain x-api-key header — Etsy''s own sanctioned endpoint, not a vendor scraping the '
            'platform on our behalf. Replaces the tiktok source (removed above) with a marketplace '
            'signal instead — no free, stable, official third-party read access to TikTok trending '
            'content exists, so this is a deliberate substitution of role (a real, sanctioned signal) '
            'rather than a like-for-like swap. Free tier: 10,000 requests/24h, 10/sec, per Etsy''s '
            'own published limits. Ships disabled: requires ETSY_CONNECTOR_ENABLED=true plus '
            'ETSY_API_KEY (free, instant self-service at etsy.com/developers/your-apps) in '
            'apps/ingestion-engine/.env, the operator''s own key and own decision, the same pattern '
            'as every other source here.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name IN ('ebay', 'etsy')")
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES
            ('amazon', 'marketplace', 'STUB', false, 'Restored by downgrade — see migration 0018 for the original legal_basis text.'),
            ('tiktok', 'social', 'STUB', false, 'Restored by downgrade — see migration 0018 for the original legal_basis text.')
        ON CONFLICT (name) DO NOTHING
        """
    )
