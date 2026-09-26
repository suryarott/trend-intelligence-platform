"""Apify Reddit source row — the new engine source added alongside
apps/ingestion-engine's apify_reddit.py connector.

Revision ID: 0033_apify_reddit_source
Revises: 0032_rotate_role_passwords
Create Date: 2026-09-26

Same shape as migrations 0019/0020/0022's rows: a trend_sources entry so
the admin Source Mgmt screen has something to read/toggle from day one,
`status='STUB'`/`enabled=false` until the operator's own Apify API token
(apps/ingestion-engine/.env) actually turns it on.

Unlike migration 0022's DataForSEO row, this one is honestly Tier 2, not
Tier-1-equivalent — see apify_reddit.py's own module docstring and
docs/DATA_ACQUISITION_TIERS.md: a vendor (Apify) scraping Reddit's
logged-out pages on our behalf, the same risk category as the
amazon.py/tiktok.py (omkarcloud) connectors this codebase removed on
2026-09-09, not a genuinely licensed data relationship. `legal_basis`
below says so plainly rather than dressing it up.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0033_apify_reddit_source"
down_revision: Union[str, None] = "0032_rotate_role_passwords"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'apify_reddit', 'social', 'STUB', false,
            'Tier 2 vendor-mediated scraping (Apify''s trudax/reddit-scraper-lite Actor scrapes '
            'Reddit''s logged-out pages on our behalf and resells the result) — added as a stopgap '
            'after reddit''s own official OAuth2 API application was rejected by Reddit''s Responsible '
            'Builder Policy review, appeal open. This is the SAME risk category this codebase removed '
            'amazon/tiktok (omkarcloud) over on 2026-09-09, not a licensed reseller relationship like '
            'dataforseo_keywords. Pay-per-result, not a free quota. Ships disabled: requires '
            'APIFY_CONNECTOR_ENABLED=true plus APIFY_API_TOKEN in apps/ingestion-engine/.env, the '
            'operator''s own account and own explicit risk decision.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'apify_reddit'")
