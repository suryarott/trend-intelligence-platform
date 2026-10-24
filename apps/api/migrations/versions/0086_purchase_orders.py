"""purchase orders: what the client has ordered and is waiting for, so the Buy List stops asking for it again.

Revision ID: 0086_purchase_orders
Revises: 0085_inventory_snapshots
Create Date: 2026-10-25

Until now a restock quantity was worked out from stock on hand alone, so the week after a client placed an order the
list asked for the same order again, and kept asking until the stock figure was updated. Now:

  purchase_orders                          one row per order the client marked as placed (Buy List "Mark as ordered"):
                                           quantity, supplier, when placed, when expected, and whether it is still on the
                                           way ('open'), arrived ('received') or was called off ('cancelled'). Tenant
                                           table: the client updates its status
  purchase_recommendations (+ on_order)    the units on the way the quantity was worked out with
  purchase_recommendation_snapshots        the same, kept with each Monday's recommendation, so its later verdict
   (+ on_order)                            subtracts what was already coming
  purchase_overrides (+ on_order)          the same, for judging a changed quantity

An open order counts as on the way until a stock count dated on or after its expected day arrives: that count should
already include it (app/purchase_orders.py).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0086_purchase_orders"
down_revision: Union[str, None] = "0085_inventory_snapshots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON purchase_orders
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.create_table(
        "purchase_orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("qty", sa.Integer, nullable=False),
        sa.Column("supplier", sa.String, nullable=True),
        sa.Column("placed_on", sa.Date, nullable=False),
        sa.Column("expected_on", sa.Date, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="open"),
        sa.Column("received_on", sa.Date, nullable=True),
        sa.Column("recommended_qty", sa.Integer, nullable=True),  # what the Buy List suggested when it was placed
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("qty > 0", name="ck_purchase_orders_qty"),
        sa.CheckConstraint("status IN ('open', 'received', 'cancelled')", name="ck_purchase_orders_status"),
        sa.CheckConstraint("expected_on >= placed_on", name="ck_purchase_orders_dates"),
    )
    op.create_index("ix_purchase_orders_org_status", "purchase_orders", ["organization_id", "status"])
    op.create_index("ix_purchase_orders_product", "purchase_orders", ["product_id"])
    op.execute("ALTER TABLE purchase_orders ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE purchase_orders FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON purchase_orders TO app_user")
    op.execute("GRANT SELECT ON purchase_orders TO app_admin")

    for table in ("purchase_recommendations", "purchase_recommendation_snapshots", "purchase_overrides"):
        op.add_column(table, sa.Column("on_order", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    for table in ("purchase_overrides", "purchase_recommendation_snapshots", "purchase_recommendations"):
        op.drop_column(table, "on_order")
    op.drop_table("purchase_orders")
