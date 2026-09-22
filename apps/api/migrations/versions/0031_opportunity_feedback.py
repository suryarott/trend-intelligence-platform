"""opportunity_feedback — §34's own named "Submit feedback/outcomes"
permission row, never built until now. Closes the real gap behind
app/tasks/opportunity.py::_compute_confidence's historical_accuracy
input, which has been hardcoded at the spec's 0.5 cold-start default
since Sprint 7 for exactly this reason (see that function's own comment,
and README's §40 acceptance-criteria sweep: "Feedback Loop — Not built").

Revision ID: 0031_opportunity_feedback
Revises: 0030_demand_signal_update_grant
Create Date: 2026-09-22

Same table shape/RLS/grant pattern as opportunities/recommendations
themselves (migration 0011_opportunity_recommendation.py) — a normal
client-writable, tenant-scoped table, nothing new architecturally. Only
app_user gets a grant here, same minimal-grant discipline as every prior
migration in this file's history: no admin screen reads this table yet,
so no app_admin grant is added speculatively — that's a future migration
once one actually needs it, not a preemptive widening now.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031_opportunity_feedback"
down_revision: Union[str, None] = "0030_demand_signal_update_grant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def upgrade() -> None:
    op.create_table(
        "opportunity_feedback",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "opportunity_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("opportunities.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("rating", sa.String, nullable=False),
        sa.Column("note", sa.Text, nullable=True),
        sa.Column("submitted_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index("ix_opportunity_feedback_organization_id", "opportunity_feedback", ["organization_id"])

    op.execute("ALTER TABLE opportunity_feedback ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE opportunity_feedback FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON opportunity_feedback
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON opportunity_feedback TO {APP_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON opportunity_feedback FROM {APP_ROLE}")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON opportunity_feedback")
    op.drop_table("opportunity_feedback")
