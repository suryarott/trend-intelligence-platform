"""rank tracker, phase 3 (docs/KEYWORD_RANK_TRACKER_PROMPT.md): Amazon's related searches, new phrases read for the rank tracker, and its switch.

Revision ID: 0099_rank_tracker_phase3
Revises: 0098_rank_tracker_phase2
Create Date: 2026-11-05

  amazon_related_searches   Amazon's own "related searches" from each Amazon search the ingestion engine already buys, until now thrown
                            away: a free source of rising phrases to suggest in the rank tracker. Market data, platform-wide, no RLS.
  collector_rank_phrases    the phrases clients track in the rank tracker that are not among the clients' own product phrases, published
                            by the API (app/tasks/client_keywords.py) like collector_seed_keywords: phrase only, never an organisation.
                            Only the Amazon snapshot collector reads it, and only while the switch below is on.
  platform switch           `rank_tracker_new_phrases`, seeded OFF: reading new phrases is paid (about $0.003 a phrase a read).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0099_rank_tracker_phase3"
down_revision: Union[str, None] = "0098_rank_tracker_phase2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "amazon_related_searches",
        sa.Column("captured_on", sa.Date, nullable=False),
        sa.Column("phrase", sa.String, nullable=False),
        sa.Column("related", sa.String(100), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("captured_on", "phrase", "related", name="pk_amazon_related_searches"),
    )
    op.create_index("ix_amazon_related_phrase_day", "amazon_related_searches", ["phrase", "captured_on"])
    op.execute("GRANT SELECT, INSERT ON amazon_related_searches TO app_ingestion")
    op.execute("GRANT SELECT ON amazon_related_searches TO app_user, app_admin")

    op.create_table(
        "collector_rank_phrases",
        sa.Column("phrase", sa.String(100), primary_key=True),
        sa.Column("rank", sa.Integer, nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON collector_rank_phrases TO app_user")
    op.execute("GRANT SELECT ON collector_rank_phrases TO app_ingestion, app_admin")

    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('rank_tracker_new_phrases', false) ON CONFLICT (name) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM platform_switches WHERE name = 'rank_tracker_new_phrases'")
    op.drop_table("collector_rank_phrases")
    op.drop_table("amazon_related_searches")
