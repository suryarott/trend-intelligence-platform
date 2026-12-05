"""Scrape jobs: a client's new product read on its market's marketplaces now, instead of at the next daily scraper run.

Revision ID: 0110_scrape_jobs
Revises: 0109_phrase_market_readings
Create Date: 2026-12-04

Written by app/scrape_jobs.py when a product is created or a catalog is uploaded (status queued). Only the search phrase and
market are ever sent to the product scraper, never the organisation or the product. Tenant-scoped (RLS), like product_enrichments.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0110_scrape_jobs"
down_revision: Union[str, None] = "0109_phrase_market_readings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "scrape_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("market", sa.String(2), nullable=False),  # US, IN (settings.market)
        sa.Column("phrase", sa.String(200), nullable=False),  # app/market_trend.search_keyword(product)
        sa.Column("status", sa.String(12), nullable=False, server_default="queued"),  # queued -> sent -> done | failed
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.CheckConstraint("market IN ('US', 'IN') AND status IN ('queued', 'sent', 'done', 'failed')", name="ck_scrape_jobs_values"),
    )
    op.create_index("ix_scrape_jobs_org_created", "scrape_jobs", ["organization_id", "created_at"])
    op.create_index("ix_scrape_jobs_phrase", "scrape_jobs", ["phrase", "market", "created_at"])
    op.create_index("ix_scrape_jobs_product", "scrape_jobs", ["product_id"])
    op.execute("ALTER TABLE scrape_jobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE scrape_jobs FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON scrape_jobs
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON scrape_jobs TO app_user")
    op.execute("GRANT SELECT ON scrape_jobs TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON scrape_jobs FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON scrape_jobs FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON scrape_jobs")
    op.drop_table("scrape_jobs")
