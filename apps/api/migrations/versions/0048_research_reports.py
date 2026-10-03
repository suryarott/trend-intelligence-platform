"""research_reports — saved Market Research reports (Google Trends via DataForSEO).

Revision ID: 0048_research_reports
Revises: 0047_v3_1_lead_time_aware_orders
Create Date: 2026-10-04

One row per paid DataForSEO call ($0.011 each). The same search by the same
organisation within the cache window reads the stored row instead of paying
again, and the rows double as the client's "recent research" list and the
per-organisation daily cap. Tenant-scoped (RLS); app_admin SELECT for support.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0048_research_reports"
down_revision: Union[str, None] = "0047_v3_1_lead_time_aware_orders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "research_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("cache_key", sa.String, nullable=False),  # hash of keywords + location + time range
        sa.Column("keywords", postgresql.JSONB, nullable=False),
        sa.Column("location", sa.String, nullable=False),
        sa.Column("time_range", sa.String, nullable=False),
        sa.Column("report", postgresql.JSONB, nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_research_reports_org_created", "research_reports", ["organization_id", "created_at"])
    op.create_index("ix_research_reports_cache_key", "research_reports", ["organization_id", "cache_key", "created_at"])
    op.execute("ALTER TABLE research_reports ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE research_reports FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON research_reports
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON research_reports TO app_user")
    op.execute("GRANT SELECT ON research_reports TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON research_reports FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON research_reports FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON research_reports")
    op.drop_index("ix_research_reports_cache_key", table_name="research_reports")
    op.drop_index("ix_research_reports_org_created", table_name="research_reports")
    op.drop_table("research_reports")
