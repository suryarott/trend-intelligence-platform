"""upside_costs and upside_picks: "Products with upside in your industries" (app/upside.py).

Revision ID: 0070_upside
Revises: 0069_collector_industries
Create Date: 2026-10-14

upside_costs   the supplier cost a client typed for a market product (by ASIN). Without one the estimate assumes 30% of the price.
upside_picks   what the list showed a client each week (score and its parts), kept so the picks can be compared with what happened 28 days
               later: until 30+ have been checked, the score is labelled "not yet checked".
Both tenant-scoped (RLS), like every per-client table.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0070_upside"
down_revision: Union[str, None] = "0069_collector_industries"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = ("upside_costs", "upside_picks")


def upgrade() -> None:
    op.create_table(
        "upside_costs",
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("asin", sa.String, primary_key=True),
        sa.Column("supplier_cost", sa.Numeric(10, 2), nullable=False),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("supplier_cost >= 0", name="ck_upside_costs_not_negative"),
    )
    op.create_table(
        "upside_picks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("week", sa.Date, nullable=False),  # the Monday of the week the list was recorded
        sa.Column("asin", sa.String, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),  # 1 = top of the list
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("parts", postgresql.JSONB, nullable=False),  # {sales_speed, virality, returns} 0-100 or null, and the inputs behind them
        sa.Column("price", sa.Numeric(10, 2), nullable=True),
        sa.Column("bought_past_month", sa.Integer, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("organization_id", "week", "asin", name="uq_upside_picks_org_week_asin"),
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
            WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """)
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO app_user")
        op.execute(f"GRANT SELECT ON {table} TO app_admin")


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"REVOKE SELECT ON {table} FROM app_admin")
        op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {table} FROM app_user")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
