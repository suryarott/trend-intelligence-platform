"""alert_rules, alert_history (Sprint 8: client dashboard surface, alerts)

Revision ID: 0012_alerts
Revises: 0011_opportunity_recommendation
Create Date: 2026-09-05

Named alert_rules/alert_history rather than §30.2's literal "alerts" —
see app/models.py's module docstring for why.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_alerts"
down_revision: Union[str, None] = "0011_opportunity_recommendation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def _create_tenant_rls(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY tenant_isolation ON {table}
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )


def upgrade() -> None:
    op.create_table(
        "alert_rules",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("rule_json", postgresql.JSONB, nullable=False),
        sa.Column("channel", sa.String, nullable=False),
        sa.Column("webhook_url", sa.String, nullable=True),
        sa.Column("active", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_alert_rules_org_active", "alert_rules", ["organization_id", "active"])
    _create_tenant_rls("alert_rules")

    op.create_table(
        "alert_history",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("alert_rule_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("alert_rules.id"), nullable=False),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("opportunity_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("opportunities.id"), nullable=False),
        sa.Column("message", sa.String, nullable=False),
        sa.Column("channel", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("dispatched_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        # Idempotency: evaluate_alerts must never fire the same rule twice
        # for the same opportunity across repeated runs.
        sa.UniqueConstraint("alert_rule_id", "opportunity_id", name="uq_alert_history_rule_opportunity"),
    )
    op.create_index("ix_alert_history_org_dispatched", "alert_history", ["organization_id", "dispatched_at"])
    _create_tenant_rls("alert_history")

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON alert_rules, alert_history TO {APP_ROLE}")


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON alert_history")
    op.drop_table("alert_history")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON alert_rules")
    op.drop_table("alert_rules")
