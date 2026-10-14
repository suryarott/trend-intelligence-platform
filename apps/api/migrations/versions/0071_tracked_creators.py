"""tracked_creators: the e-commerce creators whose newest posts are read every week (market upside, virality part).

Revision ID: 0071_tracked_creators
Revises: 0070_upside
Create Date: 2026-10-14

Filled two ways: the discovery run (apps/ingestion-engine app/connectors/creator_discovery.py) adds accounts that sell and have 10k+
followers as `pending`; an admin adds accounts by hand (Admin -> Creators) and approves or rejects. Only `approved` creators are tracked.
Public accounts, the same for every client, so no organisation id and no row-level security (like collector_seed_keywords). The handle is
stored lower case, without "@", so one account is one row per platform.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0071_tracked_creators"
down_revision: Union[str, None] = "0070_upside"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tracked_creators",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("platform", sa.String, nullable=False),
        sa.Column("handle", sa.String, nullable=False),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("followers", sa.BigInteger, nullable=True),
        sa.Column("profile_url", sa.Text, nullable=False),
        sa.Column("selling_signals", postgresql.ARRAY(sa.String), nullable=False, server_default="{}"),
        sa.Column("status", sa.String, nullable=False, server_default="pending"),
        sa.Column("source", sa.String, nullable=False),  # discovery | admin
        sa.Column("added_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_tracked_on", sa.Date, nullable=True),
        sa.UniqueConstraint("platform", "handle", name="uq_tracked_creators_platform_handle"),
        sa.CheckConstraint("platform IN ('TikTok', 'Instagram', 'YouTube')", name="ck_tracked_creators_platform"),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="ck_tracked_creators_status"),
        sa.CheckConstraint("source IN ('discovery', 'admin')", name="ck_tracked_creators_source"),
        sa.CheckConstraint("handle = lower(handle) AND handle NOT LIKE '@%'", name="ck_tracked_creators_handle"),
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON tracked_creators TO app_user")
    op.execute("GRANT SELECT, INSERT, UPDATE ON tracked_creators TO app_ingestion")
    op.execute("GRANT SELECT ON tracked_creators TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON tracked_creators FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON tracked_creators FROM app_ingestion")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON tracked_creators FROM app_user")
    op.drop_table("tracked_creators")
