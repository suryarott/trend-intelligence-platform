"""Sprint 10 — audit_logs (§30.2, §37 NFR "Audit logging": "All write
operations to client data and all admin actions logged immutably").

Revision ID: 0015_audit_logs
Revises: 0014_admin_grants
Create Date: 2026-09-01

Matches §30.2's own schema exactly (id, actor_user_id nullable FK users,
organization_id nullable, action, entity_type, entity_id, details_json,
created_at). No RLS: this sprint only wires writes from admin actions
(app/audit.py::write_audit_log(), called from every admin router's
mutating endpoint) and reads them back from a single admin-only endpoint
(GET /admin/audit-logs) — there's no client-facing screen reading this
table yet, so a client-scoped RLS policy would be dead code with nothing
to prove it against. `organization_id` is nullable specifically because
not every admin action is scoped to one org (e.g. publishing a
scoring_rules version is platform-wide).

"Logged immutably" is enforced with an explicit REVOKE, not just a
narrower GRANT — migration 0001's `ALTER DEFAULT PRIVILEGES IN SCHEMA
public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user` fires
for every table this schema creates afterward, this one included, so
granting only SELECT/INSERT here does nothing to take UPDATE/DELETE
back away — a real bug caught by actually trying an UPDATE as app_user
against the live table, not by reading the GRANT line and assuming it
was sufficient. The REVOKE below is what actually does the work.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015_audit_logs"
down_revision: Union[str, None] = "0014_admin_grants"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"


def upgrade() -> None:
    op.create_table(
        "audit_logs",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String, nullable=False),
        sa.Column("entity_type", sa.String, nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("details_json", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_audit_logs_org_created", "audit_logs", ["organization_id", "created_at"])
    op.execute(f"GRANT SELECT, INSERT ON audit_logs TO {APP_ROLE}")
    # The GRANT above is not what makes this immutable — migration 0001's
    # ALTER DEFAULT PRIVILEGES already handed app_user UPDATE/DELETE on
    # this table the moment it was created. This REVOKE is.
    op.execute(f"REVOKE UPDATE, DELETE ON audit_logs FROM {APP_ROLE}")


def downgrade() -> None:
    op.drop_table("audit_logs")
