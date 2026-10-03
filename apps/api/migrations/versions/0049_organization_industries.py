"""organizations.industries: a client can pick several industries.

Revision ID: 0049_organization_industries
Revises: 0048_research_reports
Create Date: 2026-10-04

Onboarding used to store one industry string. The industries now drive which
"market idea" products a client is scored against (app/market_watchlist.py), so
they are a list; organizations.industry stays as the first one for the places
that show a single label. Existing rows are backfilled from industry.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0049_organization_industries"
down_revision: Union[str, None] = "0048_research_reports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "organizations",
        sa.Column("industries", postgresql.ARRAY(sa.String), nullable=False, server_default=sa.text("'{}'")),
    )
    op.execute("UPDATE organizations SET industries = ARRAY[industry] WHERE industry IS NOT NULL")


def downgrade() -> None:
    op.drop_column("organizations", "industries")
