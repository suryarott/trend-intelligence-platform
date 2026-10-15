"""competitor_stock_checks, and price_events kind competitor_out_of_stock (app/stock_checks.py, app/tasks/stock_checks.py).

Revision ID: 0075_competitor_stock
Revises: 0074_phrase_virality_basis
Create Date: 2026-10-14

A Google Shopping search result carries no stock status, but the product's own page does: each seller with its availability
("in_stock", ...). Probed 2026-10-14: 6 listings, every seller reported, $0.002 a listing. So for each followed product the cheapest
competitor listings of its newest reading are looked up about weekly; a seller that was in stock and no longer is raises a
competitor_out_of_stock price event. Public market data, shared by every client tracking the phrase (like merchant_search_prices):
no organisation id, no row-level security.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0075_competitor_stock"
down_revision: Union[str, None] = "0074_phrase_virality_basis"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_KINDS = "('undercut', 'market_moved', 'cheapest_gone', 'market_lost')"
NEW_KINDS = "('undercut', 'market_moved', 'cheapest_gone', 'market_lost', 'competitor_out_of_stock')"


def upgrade() -> None:
    op.create_table(
        "competitor_stock_checks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("listing_id", sa.String, nullable=False),
        sa.Column("location_code", sa.Integer, nullable=False),
        sa.Column("language_code", sa.String, nullable=False),
        sa.Column("keyword", sa.String, nullable=False),  # the phrase whose reading the listing came from
        sa.Column("title", sa.Text, nullable=True),
        sa.Column("status", sa.String, nullable=False),  # pending | done | failed
        sa.Column("task_id", sa.String, nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("posted_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sellers", postgresql.JSONB, nullable=True),  # [{name, availability, price, currency}]
        sa.Column("error", sa.Text, nullable=True),
        sa.CheckConstraint("status IN ('pending', 'done', 'failed')", name="ck_competitor_stock_checks_status"),
    )
    op.create_index("ix_competitor_stock_checks_listing", "competitor_stock_checks", ["listing_id", "location_code", "posted_at"])
    op.create_index("ix_competitor_stock_checks_pending", "competitor_stock_checks", ["status"], postgresql_where=sa.text("status = 'pending'"))
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON competitor_stock_checks TO app_user")
    op.execute("GRANT SELECT ON competitor_stock_checks TO app_admin")
    op.drop_constraint("ck_price_events_kind", "price_events")
    op.create_check_constraint("ck_price_events_kind", "price_events", f"kind IN {NEW_KINDS}")


def downgrade() -> None:
    op.execute("DELETE FROM price_events WHERE kind = 'competitor_out_of_stock'")
    op.drop_constraint("ck_price_events_kind", "price_events")
    op.create_check_constraint("ck_price_events_kind", "price_events", f"kind IN {OLD_KINDS}")
    op.execute("REVOKE SELECT ON competitor_stock_checks FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON competitor_stock_checks FROM app_user")
    op.drop_table("competitor_stock_checks")
