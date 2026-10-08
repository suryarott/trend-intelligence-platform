"""price_events: what changed in the market for a product the client follows (competitor pricing phase 2).

Revision ID: 0065_price_events
Revises: 0064_review_sentiment
Create Date: 2026-10-09

One row per product, kind and market reading, written by app/tasks/price_events.py when a new Google Shopping reading differs from the
one before it: a competitor newly undercuts the client's price, the typical price moves, the cheapest competitor is no longer listed,
or the market can no longer be read. The client sees them on the Pricing screen whether or not they set up an alert; a rule
{"metric": "price_event"} on the Alert Rules screen also sends them by email or webhook (the same opt-in as demand events, so nobody
gets email they did not ask for). Tenant-scoped, row-level security like demand_events.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0065_price_events"
down_revision: Union[str, None] = "0064_review_sentiment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON price_events
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def upgrade() -> None:
    op.create_table(
        "price_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        # The market reading (merchant_search_prices.id) that showed the change. No foreign key: the event is the record.
        sa.Column("reading_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("headline", sa.String, nullable=False),
        sa.Column("details", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("acknowledged_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("notified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("notify_status", sa.String, nullable=True),  # sent | failed | skipped
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("product_id", "kind", "reading_id", name="uq_price_events_product_kind_reading"),
        sa.CheckConstraint("kind IN ('undercut', 'market_moved', 'cheapest_gone', 'market_lost')", name="ck_price_events_kind"),
    )
    op.create_index("ix_price_events_org_created", "price_events", ["organization_id", "created_at"])
    op.execute("ALTER TABLE price_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE price_events FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY)
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON price_events TO app_user")
    op.execute("GRANT SELECT ON price_events TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON price_events FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON price_events FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON price_events")
    op.drop_table("price_events")
