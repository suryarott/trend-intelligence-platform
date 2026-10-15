"""phrase_virality.basis: what velocity and volatility were read from (platform counts, owner 2026-10-14).

Revision ID: 0074_phrase_virality_basis
Revises: 0073_phrase_virality
Create Date: 2026-10-14

Velocity and volatility now come from the platforms' own counts (hashtag post counts, Google's weekly interest) instead of how many
signals our collectors fetched, which measured our fetching as much as the market. basis = {"velocity": "...", "volatility": "..."}
says which count each was read from, for the card.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0074_phrase_virality_basis"
down_revision: Union[str, None] = "0073_phrase_virality"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("phrase_virality", sa.Column("basis", postgresql.JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column("phrase_virality", "basis")
