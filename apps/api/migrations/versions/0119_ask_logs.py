"""Ask (docs/RAG_PLAN.md, phase 3): ask_logs, one row per question a client asks.

Revision ID: 0119_ask_logs
Revises: 0118_knowledge_chunks
Create Date: 2026-12-11

What was asked, what came back (status, the cited answer, the knowledge_chunks ids shown) and how long it took. The rows with a
model call (answered, no_answer, unavailable) count against settings.ask_per_org_per_day; all of them feed the golden set and the
admin view (phase 4). Tenant-scoped (RLS). source_ids has no foreign key: a card can leave the index after it was cited.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0119_ask_logs"
down_revision: Union[str, None] = "0118_knowledge_chunks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

POLICY = """
    CREATE POLICY tenant_isolation ON ask_logs
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.create_table(
        "ask_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("question", sa.String(300), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("answer", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("source_ids", postgresql.ARRAY(postgresql.UUID(as_uuid=True)), nullable=False, server_default="{}"),
        sa.Column("latency_ms", sa.Integer, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('answered', 'no_answer', 'not_enough_data', 'limit_reached', 'unavailable')", name="ck_ask_logs_status"),
    )
    op.create_index("ix_ask_logs_org_created", "ask_logs", ["organization_id", "created_at"])
    op.execute("ALTER TABLE ask_logs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE ask_logs FORCE ROW LEVEL SECURITY")
    op.execute(POLICY)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ask_logs TO app_user")
    op.execute("GRANT SELECT ON ask_logs TO app_admin")


def downgrade() -> None:
    op.drop_table("ask_logs")
