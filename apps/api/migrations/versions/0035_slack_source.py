"""Slack source row — the engine source added alongside
apps/ingestion-engine's slack.py connector.

Revision ID: 0035_slack_source
Revises: 0034_apify_social_sources
Create Date: 2026-09-26

category='curated', not 'social': this reads the operator's OWN workspace
(a live, first-party counterpart to the seed list), not a public social
platform. Same STUB/disabled shape as every other engine source until the
operator's own bot token turns it on.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0035_slack_source"
down_revision: Union[str, None] = "0034_apify_social_sources"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO trend_sources (name, category, status, enabled, legal_basis)
        VALUES (
            'slack', 'curated', 'STUB', false,
            'Official Slack Web API (read-only bot token), limited to the operator''s OWN workspace and '
            'only the channels the bot is invited into — Tier 3 first-party/curated data via a Tier 1 '
            'mechanism. Own-workspace only because Slack''s API terms forbid persistently storing, or '
            'using to benefit other organizations, another organization''s API data; the connector '
            'refuses any token whose workspace differs from SLACK_TEAM_ID. Stores a short text snippet, '
            'channel name and engagement counts only — never author identity. Ships disabled: requires '
            'SLACK_CONNECTOR_ENABLED=true plus SLACK_BOT_TOKEN/SLACK_TEAM_ID in apps/ingestion-engine/.env.'
        )
        ON CONFLICT (name) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM trend_sources WHERE name = 'slack'")
