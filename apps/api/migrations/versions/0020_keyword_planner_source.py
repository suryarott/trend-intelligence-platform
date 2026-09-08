"""Keyword Planner source row — the new engine source added alongside
apps/ingestion-engine's keyword_planner.py connector.

Revision ID: 0020_keyword_planner_source
Revises: 0019_youtube_source
Create Date: 2026-09-08

Same shape as migrations 0018/0019's rows: a trend_sources entry so the
admin Source Mgmt screen (§27.21) has something to read/toggle from day
one, `status='STUB'`/`enabled=false` until the operator's own Google Ads
developer token + OAuth credentials (apps/ingestion-engine/.env) actually
turn it on. Like youtube (0019), this is genuinely Tier 1
(docs/DATA_ACQUISITION_TIERS.md) — the official Google Ads API, not a
vendor scrape.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0020_keyword_planner_source"
down_revision: Union[str, None] = "0019_youtube_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'keyword_planner', 'search', 'STUB', false,
            'The official Google Ads API (KeywordPlanIdeaService.GenerateKeywordIdeas) — Google''s '
            'own sanctioned endpoint for keyword search-volume and trend data, not a scrape or a '
            'vendor intermediary (contrast amazon/tiktok). Replaces an earlier idea of wrapping '
            'github.com/iamaris/kwplanner, investigated and rejected: that project''s last commit '
            'was 2021, built against the legacy AdWords API Google fully decommissioned in April '
            '2022. Needs more setup than any other source here — a Google Ads developer token '
            '(manual Google review for real/"Basic" access, not instant) plus a one-time OAuth '
            'consent flow for a refresh token. Ships disabled: requires '
            'KEYWORD_PLANNER_CONNECTOR_ENABLED=true plus five credential fields in '
            'apps/ingestion-engine/.env, the operator''s own tokens and own decision, the same '
            'pattern as every other source here.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'keyword_planner'")
