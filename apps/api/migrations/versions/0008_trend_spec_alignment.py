"""Align trends/raw_signals with §12-14 as written (Sprint 3-4 retrofit)

Revision ID: 0008_trend_spec_alignment
Revises: 0007_raw_signals_trends
Create Date: 2026-09-01

0007 shipped a working pipeline that passed its own exit criteria, but a
side-by-side read of the source document's §11-14 (prompted by a direct
question: "are we adding all open-source ingestion points?") surfaced
several real gaps against what's actually written, not just calibration
choices:

- trend_type is spec'd multi-label ("not exclusive of Gen Z but not
  limited to it"), shipped single-label.
- No canonicalization/alias step (§13 steps 1-2) before semantic dedup.
- No engagement ingestion, so merges couldn't "sum engagement metrics,
  not average" (§13's explicit rule) — there was nothing to sum.
- No confidence-gated classification review (§14: softmax_top_score <
  0.55 -> admin review).
- New trends promoted straight to an 'active' status; spec promotes to
  UNVALIDATED, with no validation-transition trigger defined yet (that's
  Sprint 5-6+ territory once lifecycle scoring exists) — so 'active' is
  retired as a term here rather than kept alongside a new status that
  means the same thing.

Existing 'active' rows are renamed to 'unvalidated' as part of this
migration (data update, not just a default-value change) — as of this
writing that's a single row (the real "recovery sandals" trend from
Sprint 3-4's own smoke test), not a bulk rewrite.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_trend_spec_alignment"
down_revision: Union[str, None] = "0007_raw_signals_trends"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def upgrade() -> None:
    # --- raw_signals: engagement ------------------------------------------
    op.add_column("raw_signals", sa.Column("engagement", sa.Integer, nullable=True))

    # --- trends: multi-label trend_type, confidence gate, engagement sum ---
    op.execute(
        "ALTER TABLE trends ALTER COLUMN trend_type TYPE character varying[] "
        "USING CASE WHEN trend_type IS NULL THEN NULL ELSE ARRAY[trend_type] END"
    )
    op.add_column("trends", sa.Column("classification_confidence", sa.Float, nullable=True))
    op.add_column(
        "trends",
        sa.Column("classification_needs_review", sa.Boolean, nullable=False, server_default="false"),
    )
    op.add_column("trends", sa.Column("total_engagement", sa.Integer, nullable=False, server_default="0"))

    op.execute("UPDATE trends SET status = 'unvalidated' WHERE status = 'active'")
    op.alter_column("trends", "status", server_default="unvalidated")

    # --- trend_aliases ------------------------------------------------------
    op.create_table(
        "trend_aliases",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column("alias_text", sa.String, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_trend_aliases_trend_id", "trend_aliases", ["trend_id"])

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON trend_aliases TO {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("trend_aliases")
    op.alter_column("trends", "status", server_default="active")
    op.execute("UPDATE trends SET status = 'active' WHERE status = 'unvalidated'")
    op.drop_column("trends", "total_engagement")
    op.drop_column("trends", "classification_needs_review")
    op.drop_column("trends", "classification_confidence")
    op.execute(
        "ALTER TABLE trends ALTER COLUMN trend_type TYPE character varying "
        "USING CASE WHEN trend_type IS NULL THEN NULL ELSE trend_type[1] END"
    )
    op.drop_column("raw_signals", "engagement")
