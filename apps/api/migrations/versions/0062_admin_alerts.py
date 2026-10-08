"""admin_alerts: what the platform admins are told about the batch jobs.

Revision ID: 0062_admin_alerts
Revises: 0061_amazon_listing_snapshots
Create Date: 2026-10-08

A check every 10 minutes (app/tasks/batch_alerts.py) reads job_runs and writes one row here per problem: a job that failed, a job that has
not run when it should have, a paid call that was skipped (budget, switch, missing key). While a problem goes on there is ONE open row
(`count` and `last_seen_at` grow), and a row closes itself when the job next succeeds. A daily summary of what ran and what it cost is
stored here too, born acknowledged, so the Admin Monitoring page can list it. The same check emails the platform admins about new rows.
Platform-wide, no organization_id, no row-level security (like job_runs).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0062_admin_alerts"
down_revision: Union[str, None] = "0061_amazon_listing_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "admin_alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("kind", sa.String, nullable=False),  # job_failed | job_missed | paid_skipped | daily_summary
        sa.Column("alert_key", sa.String, nullable=False),  # kind:job[:reason]; one OPEN row per key
        sa.Column("job_name", sa.String, nullable=True),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("details", postgresql.JSONB, nullable=True),
        sa.Column("count", sa.Integer, nullable=False, server_default="1"),  # runs that showed this problem
        sa.Column("first_seen_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("emailed_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("acknowledged_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("resolved_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('job_failed', 'job_missed', 'paid_skipped', 'daily_summary')", name="ck_admin_alerts_kind"),
    )
    op.create_index("ix_admin_alerts_first_seen", "admin_alerts", ["first_seen_at"])
    op.create_index(
        "uq_admin_alerts_one_open_per_key", "admin_alerts", ["alert_key"], unique=True,
        postgresql_where=sa.text("acknowledged_at IS NULL AND resolved_at IS NULL"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON admin_alerts TO app_user")
    op.execute("GRANT SELECT ON admin_alerts TO app_admin")
    # the alert emails go to the platform admins, found through the cross-tenant role: it must be able to read role names (static reference data)
    op.execute("GRANT SELECT ON roles TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON roles FROM app_admin")
    op.execute("REVOKE SELECT ON admin_alerts FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON admin_alerts FROM app_user")
    op.drop_table("admin_alerts")
