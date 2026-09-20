"""Cache Trend.novelty_score — closing a real determinism gap found live.

Revision ID: 0029_trend_novelty_score
Revises: 0028_admin_forecasting_grants
Create Date: 2026-09-20

app/tasks/relevance.py's own module docstring promises: "Every input that
needs an LLM call ... is lazily computed once and cached on the row ...
This is what makes the exit criteria's 'fixed inputs reproduce identical
scores' hold." True for audience_embedding/geography/price_band/
has_purchase_intent, but _novelty_input() never actually cached anything
— it called get_llm_client().score_novelty() fresh on every single run,
with no column to cache into and no check-before-call. Never observable
before today: no environment in this codebase's history has ever had a
working LLM key configured, so every call silently degraded to the
neutral 0.5 fallback every time — the non-determinism this migration
fixes only became visible once a real key (Groq) made score_novelty()
actually return a real, sampled-therefore-slightly-variable value.

Nullable, no backfill: same "compute lazily on first read" pattern as
audience_embedding, not something existing rows need populated up front.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029_trend_novelty_score"
down_revision: Union[str, None] = "0028_admin_forecasting_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("trends", sa.Column("novelty_score", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("trends", "novelty_score")
