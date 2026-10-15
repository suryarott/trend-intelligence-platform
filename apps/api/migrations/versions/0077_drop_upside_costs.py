"""Drop upside_costs: the supplier cost a client could type for a market product (owner, 2026-10-14).

Revision ID: 0077_drop_upside_costs
Revises: 0076_market_product_phrases
Create Date: 2026-10-14

Estimated returns left the upside score, so a typed supplier cost changed nothing that mattered; the editor and its table go, and the
returns shown on a card always assume 30% of the price.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0077_drop_upside_costs"
down_revision: Union[str, None] = "0076_market_product_phrases"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("upside_costs")  # its policy and grants go with it


def downgrade() -> None:
    op.create_table(
        "upside_costs",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("asin", sa.String, primary_key=True),
        sa.Column("supplier_cost", sa.Numeric(10, 2), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("supplier_cost >= 0", name="ck_upside_costs_not_negative"),
    )
    op.execute("ALTER TABLE upside_costs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE upside_costs FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON upside_costs
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    """)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON upside_costs TO app_user")
    op.execute("GRANT SELECT ON upside_costs TO app_admin")
