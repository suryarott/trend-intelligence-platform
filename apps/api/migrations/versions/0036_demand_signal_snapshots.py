"""demand_signal_snapshots — an immutable weekly copy of every product-level
DemandSignal, so forecast_outcomes can actually be written.

Revision ID: 0036_demand_signal_snapshots
Revises: 0035_slack_source
Create Date: 2026-09-27

The bug this fixes: product_demand_signals is one row per (product, trend),
overwritten by every weekly demand_signal run (which also resets
computed_at). forecast_outcomes_tracking ran 30 minutes later, measured
each prediction's outcome window from that just-reset computed_at, found
the window in the future, and skipped it — every week, forever. It also
deduplicated on product_demand_signal_id, which is the same id every week,
so even a working window could only ever score one week per product.
Net effect: forecast_outcomes was never written, and Phase 2 of
docs/FORECASTING_ENGINE_PLAN.md could never start.

Fix: demand_signal also appends one row per product-level prediction per
run into this table and never updates it. forecast_outcomes scores
snapshots (one outcome per snapshot, enforced by a unique column), so each
week's prediction is judged against the week that followed it.

Tenant-scoped with the same RLS policy as every other forecasting table.
app_forecasting may INSERT and SELECT but not UPDATE/DELETE — the history
is append-only by grant, not just by convention.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036_demand_signal_snapshots"
down_revision: Union[str, None] = "0035_slack_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"
ADMIN_ROLE = "app_admin"
FORECASTING_ROLE = "app_forecasting"


def upgrade() -> None:
    op.create_table(
        "demand_signal_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column(
            "product_demand_signal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("product_demand_signals.id"),
            nullable=True,
        ),
        sa.Column("demand_signal", sa.Numeric, nullable=False),
        sa.Column("confidence", sa.Numeric, nullable=True),
        sa.Column("forecast_rules_version", sa.String, nullable=False),
        sa.Column("snapshot_date", sa.Date, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        # A same-day re-run keeps the first snapshot (ON CONFLICT DO NOTHING).
        sa.UniqueConstraint(
            "product_id", "trend_id", "snapshot_date", name="uq_demand_signal_snapshots_product_trend_date"
        ),
    )
    op.create_index("ix_demand_signal_snapshots_organization_id", "demand_signal_snapshots", ["organization_id"])

    op.execute("ALTER TABLE demand_signal_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE demand_signal_snapshots FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON demand_signal_snapshots
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )

    op.add_column(
        "forecast_outcomes",
        sa.Column(
            "demand_signal_snapshot_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("demand_signal_snapshots.id"),
            nullable=True,
            unique=True,
        ),
    )

    op.execute(f"GRANT SELECT ON demand_signal_snapshots TO {APP_ROLE}")
    op.execute(f"GRANT SELECT ON demand_signal_snapshots TO {ADMIN_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON demand_signal_snapshots TO {FORECASTING_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT, INSERT ON demand_signal_snapshots FROM {FORECASTING_ROLE}")
    op.execute(f"REVOKE SELECT ON demand_signal_snapshots FROM {ADMIN_ROLE}")
    op.execute(f"REVOKE SELECT ON demand_signal_snapshots FROM {APP_ROLE}")
    op.drop_column("forecast_outcomes", "demand_signal_snapshot_id")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON demand_signal_snapshots")
    op.drop_table("demand_signal_snapshots")
