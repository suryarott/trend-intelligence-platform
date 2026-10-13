"""creator_watches: client-saved public social creators."""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0067_creator_watches"
down_revision: Union[str, None] = "0066_keyword_seasonal_outlook"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "creator_watches",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String, nullable=False),
        sa.Column("creator_key", sa.String, nullable=False),
        sa.Column("creator_name", sa.String, nullable=False),
        sa.Column("profile_url", sa.Text, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organization_id", "platform", "creator_key", name="uq_creator_watches_org_creator"),
        sa.CheckConstraint("platform IN ('TikTok', 'YouTube')", name="ck_creator_watches_platform"),
    )
    op.create_index("ix_creator_watches_org_created", "creator_watches", ["organization_id", "created_at"])
    op.execute("ALTER TABLE creator_watches ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE creator_watches FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON creator_watches
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON creator_watches TO app_user")
    op.execute("GRANT SELECT ON creator_watches TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON creator_watches FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON creator_watches FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON creator_watches")
    op.drop_table("creator_watches")
