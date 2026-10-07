"""platform_switches: on/off levers an admin can pull without a deploy.

Revision ID: 0060_platform_switches
Revises: 0059_onboarding_runs
Create Date: 2026-10-07

The first lever is `onboarding_analysis`: the analysis that runs when a client uploads products spends money on paid data
(about $0.20 to $1.70 a run). The environment flag that switches it off needs a redeploy; this row does not. A missing row means
on. Platform-wide, no organization_id, so no row-level security (like trend_sources).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0060_platform_switches"
down_revision: Union[str, None] = "0059_onboarding_runs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "platform_switches",
        sa.Column("name", sa.String, primary_key=True),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
    )
    op.execute("INSERT INTO platform_switches (name, enabled) VALUES ('onboarding_analysis', true)")
    op.execute("GRANT SELECT, INSERT, UPDATE ON platform_switches TO app_user")
    op.execute("GRANT SELECT ON platform_switches TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON platform_switches FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON platform_switches FROM app_user")
    op.drop_table("platform_switches")
