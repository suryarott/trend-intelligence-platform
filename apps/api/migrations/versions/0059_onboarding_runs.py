"""onboarding_runs: the analysis that runs when a client uploads their products, and its progress.

Revision ID: 0059_onboarding_runs
Revises: 0058_social_counters
Create Date: 2026-10-06

When a client's products are saved, a pipeline (app/tasks/onboarding.py) collects what the platform knows about them: Google
search history, search volume, market signals, social buzz and competitor prices; matches trends to the products; and
forecasts. One row per run, with each step's status and cost as it goes, so the screen can show progress and the cost of an
analysis is on record. At most one run per organization is `running` at a time (partial unique index).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0059_onboarding_runs"
down_revision: Union[str, None] = "0058_social_counters"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "onboarding_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("trigger", sa.String, nullable=False),  # catalog_upload | manual
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String, nullable=False, server_default="running"),
        sa.Column("steps", postgresql.JSONB, nullable=False, server_default="[]"),  # [{key, label, status, detail, cost_usd, ...}]
        sa.Column("keywords", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("product_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("budget_usd", sa.Numeric(8, 2), nullable=False),
        sa.Column("spent_usd", sa.Numeric(8, 4), nullable=False, server_default="0"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('running', 'completed', 'failed')", name="ck_onboarding_runs_status"),
    )
    op.create_index("ix_onboarding_runs_org_created", "onboarding_runs", ["organization_id", "created_at"])
    op.create_index("uq_onboarding_one_running", "onboarding_runs", ["organization_id"], unique=True, postgresql_where=sa.text("status = 'running'"))
    op.execute("ALTER TABLE onboarding_runs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE onboarding_runs FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY tenant_isolation ON onboarding_runs "
        "USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid) "
        "WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON onboarding_runs TO app_user")
    op.execute("GRANT SELECT ON onboarding_runs TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON onboarding_runs FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON onboarding_runs FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON onboarding_runs")
    op.drop_table("onboarding_runs")
