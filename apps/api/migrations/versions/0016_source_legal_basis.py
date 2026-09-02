"""Update trend_sources.legal_basis for google_trends/reddit now that
both have real connector code (migration 0013 seeded them with "not yet
implemented"-flavored text, written before either connector existed).

Revision ID: 0016_source_legal_basis
Revises: 0015_audit_logs
Create Date: 2026-09-01

Data-only migration — no schema change. The gate these two sources sit
behind was never really about missing code; it was and remains a ToS/
licensing judgment call the operator makes by setting
GOOGLE_TRENDS_CONNECTOR_ENABLED / REDDIT_CONNECTOR_ENABLED, not something
this migration decides on anyone's behalf.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0016_source_legal_basis"
down_revision: Union[str, None] = "0015_audit_logs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE trend_sources SET legal_basis =
            'No official public API; connector implemented via pytrends (unofficial, scrapes '
            'the public trends.google.com frontend) as of the ingestion-unstubbing pass. Real '
            'ToS exposure at volume, same as any unofficial-API integration — gated behind '
            'GOOGLE_TRENDS_CONNECTOR_ENABLED, an operator decision to accept that risk, not a '
            'missing-code blocker. See app/connectors/google_trends.py.'
        WHERE name = 'google_trends'
        """
    )
    op.execute(
        """
        UPDATE trend_sources SET legal_basis =
            'Real OAuth2 client-credentials integration implemented against the official Reddit '
            'API as of the ingestion-unstubbing pass. Reddit''s 2023 API terms changed pricing/'
            'commercial-use rules — worth reviewing current terms before this scales inside a '
            'paid product. Gated behind REDDIT_CONNECTOR_ENABLED + real credentials '
            '(reddit_client_id/reddit_client_secret), not a missing-code blocker. '
            'See app/connectors/reddit.py.'
        WHERE name = 'reddit'
        """
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE trend_sources SET legal_basis =
            'No official public API; pytrends (unofficial scraper) carries ToS risk — blocked '
            'pending a licensed provider decision (e.g. SerpApi). See app/connectors/google_trends.py.'
        WHERE name = 'google_trends'
        """
    )
    op.execute(
        """
        UPDATE trend_sources SET legal_basis =
            'Gated on a licensing/API-terms review that has not happened yet. See app/connectors/reddit.py.'
        WHERE name = 'reddit'
        """
    )
