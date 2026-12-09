"""Amazon page 1 (docs/SEO_RANK_PLAN.md, part A): the changes a client made to a listing, and a rank event for reaching page 1.

Revision ID: 0113_listing_changes
Revises: 0112_personal_whatsapp
Create Date: 2026-12-09

listing_changes: a client marks "I changed this listing" (title, price, images, coupon, other) on a day, so the rank history can show
the rank before and after. Tenant-scoped (RLS), like the other rank tracker tables (migration 0098).

rank_events gains the kind entered_page1: the listing moved onto Amazon's page 1 (organic places 11-16) from below it. A move straight
into the top 10 stays entered_top10.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0113_listing_changes"
down_revision: Union[str, None] = "0112_personal_whatsapp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

POLICY = """
    CREATE POLICY tenant_isolation ON {table}
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""
OLD_KINDS = "'moved_up', 'moved_down', 'entered_top10', 'left_top10', 'dropped_out', 'found'"


def upgrade() -> None:
    op.create_table(
        "listing_changes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("changed_on", sa.Date, nullable=False),
        sa.Column("what", sa.String(10), nullable=False),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("what IN ('title', 'price', 'images', 'coupon', 'other')", name="ck_listing_changes_what"),
    )
    op.create_index("ix_listing_changes_product", "listing_changes", ["product_id", "changed_on"])
    op.execute("ALTER TABLE listing_changes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE listing_changes FORCE ROW LEVEL SECURITY")
    op.execute(POLICY.format(table="listing_changes"))
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON listing_changes TO app_user")
    op.execute("GRANT SELECT ON listing_changes TO app_admin")

    op.drop_constraint("ck_rank_events_kind", "rank_events", type_="check")
    op.create_check_constraint("ck_rank_events_kind", "rank_events", f"kind IN ({OLD_KINDS}, 'entered_page1')")


def downgrade() -> None:
    op.execute("DELETE FROM rank_events WHERE kind = 'entered_page1'")
    op.drop_constraint("ck_rank_events_kind", "rank_events", type_="check")
    op.create_check_constraint("ck_rank_events_kind", "rank_events", f"kind IN ({OLD_KINDS})")
    op.drop_table("listing_changes")
