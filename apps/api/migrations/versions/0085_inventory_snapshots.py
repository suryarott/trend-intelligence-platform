"""inventory snapshots: every stock count we are given, and when the current one was taken.

Revision ID: 0085_inventory_snapshots
Revises: 0084_v3_1_net_of_sales_lift
Create Date: 2026-10-25

Until now `product_inventory.current_stock` was a number typed once (catalogue upload or the product page) with no date:
every restock quantity rested on it however old it was. Now:

  product_inventory (+ stock_as_of,        when the current stock count was taken, and where it came from
   stock_source)                           ('csv' | 'manual' | 'shopify'); the Buy List shows "stock updated N days ago"
  inventory_snapshots                      every count as it arrived (append-only: SELECT and INSERT only, like the
                                           outcome ledger), the history later work needs to tell real stockouts and to
                                           judge a recommendation against the stock it really had

Existing counts get stock_as_of = the row's updated_at, which is the latest that count can have been entered (any edit of
the row moves it), and stock_source NULL (not known). No snapshot is invented for them.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0085_inventory_snapshots"
down_revision: Union[str, None] = "0084_v3_1_net_of_sales_lift"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON inventory_snapshots
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.add_column("product_inventory", sa.Column("stock_as_of", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("product_inventory", sa.Column("stock_source", sa.String(), nullable=True))
    op.execute("UPDATE product_inventory SET stock_as_of = updated_at WHERE current_stock IS NOT NULL")

    op.create_table(
        "inventory_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        # As reported: Shopify can report a negative count for an oversold variant. product_inventory.current_stock gets 0.
        sa.Column("on_hand", sa.Integer, nullable=False),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("as_of", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("source IN ('csv', 'manual', 'shopify')", name="ck_inventory_snapshots_source"),
    )
    op.create_index("ix_inventory_snapshots_product_as_of", "inventory_snapshots", ["product_id", "as_of"])
    op.execute("ALTER TABLE inventory_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE inventory_snapshots FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY)
    op.execute("GRANT SELECT, INSERT ON inventory_snapshots TO app_user")
    # Migration 0001's default privileges also hand app_user UPDATE and DELETE on every new table (see 0057): revoked here.
    op.execute("REVOKE UPDATE, DELETE ON inventory_snapshots FROM app_user")
    op.execute("GRANT SELECT ON inventory_snapshots TO app_admin")


def downgrade() -> None:
    op.drop_table("inventory_snapshots")
    op.drop_column("product_inventory", "stock_source")
    op.drop_column("product_inventory", "stock_as_of")
