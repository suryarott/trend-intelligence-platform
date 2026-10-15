"""phrase_virality: the trend-strength virality formula worked out for each client search phrase (app/phrase_virality.py).

Revision ID: 0073_phrase_virality
Revises: 0072_upside_checks
Create Date: 2026-10-14

One row per phrase, refreshed daily by compute_phrase_virality from the phrase's own signals (raw_signals.query = the phrase): velocity
(30%), persistence (20%), source confirmation (20%), commercial intent (15%), novelty (10%) and a volatility penalty (-15%), each 0-1, and
the score 0-100. The market upside list reads it as the virality part. Phrases are public search terms (like collector_seed_keywords),
so no organisation id and no row-level security.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0073_phrase_virality"
down_revision: Union[str, None] = "0072_upside_checks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "phrase_virality",
        sa.Column("phrase", sa.String, primary_key=True),
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("signals", sa.Integer, nullable=False),
        sa.Column("velocity", sa.Float, nullable=False),
        sa.Column("persistence", sa.Float, nullable=False),
        sa.Column("source_confirmation", sa.Float, nullable=False),
        sa.Column("commercial_intent", sa.Float, nullable=False),
        sa.Column("novelty", sa.Float, nullable=False),
        sa.Column("novelty_scored_at", sa.TIMESTAMP(timezone=True), nullable=True),  # the AI novelty score is kept 30 days
        sa.Column("volatility_penalty", sa.Float, nullable=False),
        sa.Column("score", sa.Float, nullable=False),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON phrase_virality TO app_user")
    op.execute("GRANT SELECT ON phrase_virality TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON phrase_virality FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON phrase_virality FROM app_user")
    op.drop_table("phrase_virality")
