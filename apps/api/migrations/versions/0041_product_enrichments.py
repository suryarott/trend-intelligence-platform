"""product_enrichments — matching a client's product to its Google Shopping
listing (DataForSEO Merchant API) to fill in pictures, specifications and
market prices.

Revision ID: 0041_product_enrichments
Revises: 0040_shopify_connections
Create Date: 2026-09-27

Two paid steps with a human in between, because a name search can return
a similar-but-different product and attaching its specs to the client's
SKU would be wrong data presented as fact:
  searching          Google Shopping search task posted for the product name
  candidates_ready   top listings stored; the client picks theirs (or none)
  fetching_details   Product Info task posted for the chosen listing
  done               images/specs/sellers stored, product updated
  dismissed | failed

One row per attempt; the latest row per product is the current state.
Tenant-scoped (RLS). app_admin SELECT for cross-org support views.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0041_product_enrichments"
down_revision: Union[str, None] = "0040_shopify_connections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "product_enrichments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("search_keyword", sa.String, nullable=False),
        sa.Column("search_task_id", sa.String, nullable=True),
        sa.Column("candidates", postgresql.JSONB, nullable=True),
        sa.Column("selected_listing_id", sa.String, nullable=True),  # Google Shopping product_id
        sa.Column("info_task_id", sa.String, nullable=True),
        sa.Column("details", postgresql.JSONB, nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("requested_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_product_enrichments_product_id", "product_enrichments", ["product_id", "created_at"])
    op.create_index("ix_product_enrichments_status", "product_enrichments", ["status"])
    op.execute("ALTER TABLE product_enrichments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE product_enrichments FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON product_enrichments
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON product_enrichments TO app_user")
    op.execute("GRANT SELECT ON product_enrichments TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON product_enrichments FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON product_enrichments FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON product_enrichments")
    op.drop_index("ix_product_enrichments_status", table_name="product_enrichments")
    op.drop_index("ix_product_enrichments_product_id", table_name="product_enrichments")
    op.drop_table("product_enrichments")
