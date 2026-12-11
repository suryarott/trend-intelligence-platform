"""Ask (docs/RAG_PLAN.md, phase 4): a client's thumbs up or down on an answer.

Revision ID: 0120_ask_feedback
Revises: 0119_ask_logs
Create Date: 2026-12-11

ask_logs.helpful: NULL until the client rates the answer (POST /ask/{id}/feedback), then true or false. RLS on ask_logs already
limits it to the client's own questions.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0120_ask_feedback"
down_revision: Union[str, None] = "0119_ask_logs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("ask_logs", sa.Column("helpful", sa.Boolean, nullable=True))


def downgrade() -> None:
    op.drop_column("ask_logs", "helpful")
