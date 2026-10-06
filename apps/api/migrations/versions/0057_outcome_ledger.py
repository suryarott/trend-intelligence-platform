"""outcome ledger: every weekly forecast and restock recommendation is kept and later scored against what happened;
plus suggested stockouts and demand-sensing events.

Revision ID: 0057_outcome_ledger
Revises: 0056_forecasting_inputs
Create Date: 2026-10-06

The foundation for knowing whether the recommendations and forecasts are any good (and for improving them from real
outcomes). Everything here is append-only by grant: the app role may SELECT and INSERT, never UPDATE or DELETE, so a
later upload or a changed rule cannot rewrite history. (Deleting a product still removes its rows: the foreign keys
cascade, and cascades run as the table owner.)

  product_forecasts (+ naive_units,         what the plain 4-week average said for the week, the code version that made
   engine_version, basis, step)             the forecast, whether it came from the product's own sales ('own') or from
                                            look-alike products ('analog'), and how many weeks after the data it is
  purchase_recommendation_snapshots         each Monday's restock recommendation per product, with everything it was
                                            based on (stock, lead time, rate and where it came from, rule version)
  purchase_recommendation_outcomes          written once, when the days the order had to cover are over: what sold,
                                            what was needed, and the verdict (right sized / too little / too much / unclear)
  forecast_week_outcomes                    written once per forecast week, when the week is over: forecast, range,
                                            plain-average forecast and the actual, with the miss and whether it was in range

  stockout_dismissals                       a stretch the client said was NOT a stockout, so it is not suggested again
  demand_events                             demand-sensing events on the client's own products (selling faster than
                                            normal, search interest surging, a matched trend accelerating), one per
                                            product, kind and week, with whether and how the client was told

Numbering: chains on 0056 (which chains on 0054). The unmerged 0055 (feature/apify-weekly-counters) must be re-chained
by whichever branch merges last.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0057_outcome_ledger"
down_revision: Union[str, None] = "0056_forecasting_inputs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON {table}
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""

LEDGER_TABLES = ("purchase_recommendation_snapshots", "purchase_recommendation_outcomes", "forecast_week_outcomes")


def _ledger_table(name: str) -> None:
    """Tenant-isolated and append-only: the app role can read and insert, nothing else."""
    op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY.format(table=name))
    op.execute(f"GRANT SELECT, INSERT ON {name} TO app_user")
    # The GRANT is not what makes it append-only: migration 0001's ALTER DEFAULT PRIVILEGES already handed app_user
    # UPDATE and DELETE the moment the table was created (see 0015_audit_logs). This REVOKE is.
    op.execute(f"REVOKE UPDATE, DELETE ON {name} FROM app_user")
    op.execute(f"GRANT SELECT ON {name} TO app_admin")


def _tenant_table(name: str) -> None:
    """Tenant-isolated, ordinary read/write (the client can undo or acknowledge)."""
    op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY.format(table=name))
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO app_user")
    op.execute(f"GRANT SELECT ON {name} TO app_admin")


def _uuid(name: str, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), **kw)


def upgrade() -> None:
    op.add_column("product_forecasts", sa.Column("naive_units", sa.Numeric(12, 2), nullable=True))
    op.add_column("product_forecasts", sa.Column("engine_version", sa.String, nullable=True))
    op.add_column("product_forecasts", sa.Column("basis", sa.String, nullable=False, server_default="own"))
    op.add_column("product_forecasts", sa.Column("step", sa.Integer, nullable=True))  # weeks after the last week of data

    op.create_table(
        "purchase_recommendation_snapshots",
        _uuid("id", primary_key=True, server_default=sa.func.gen_random_uuid()),
        _uuid("organization_id", nullable=False),
        _uuid("product_id", nullable=False),
        sa.Column("snapshot_date", sa.Date, nullable=False),  # the Monday it was taken
        _uuid("trend_id", nullable=True),  # no foreign key: a merged or removed trend must not erase the record
        sa.Column("recommended_qty", sa.Integer, nullable=False),
        sa.Column("risk_level", sa.String, nullable=False),
        sa.Column("trend_driven", sa.Boolean, nullable=False),
        sa.Column("demand_uplift_multiplier", sa.Numeric, nullable=False),
        sa.Column("weekly_rate", sa.Numeric(12, 2), nullable=True),
        sa.Column("rate_source", sa.String, nullable=False),
        sa.Column("stock_at_decision", sa.Integer, nullable=False),
        sa.Column("safety_stock_units", sa.Integer, nullable=False),
        sa.Column("lead_time_days", sa.Integer, nullable=True),
        sa.Column("moq", sa.Integer, nullable=False, server_default="1"),
        sa.Column("horizon_days", sa.Integer, nullable=False),  # lead time + cover window: the days an order has to cover
        sa.Column("scoring_rules_version", sa.String, nullable=False),
        sa.Column("forecast_method", sa.String, nullable=True),
        sa.Column("engine_version", sa.String, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("product_id", "snapshot_date", name="uq_rec_snapshots_product_date"),
    )
    op.create_index("ix_rec_snapshots_org_date", "purchase_recommendation_snapshots", ["organization_id", "snapshot_date"])
    _ledger_table("purchase_recommendation_snapshots")

    op.create_table(
        "purchase_recommendation_outcomes",
        _uuid("id", primary_key=True, server_default=sa.func.gen_random_uuid()),
        _uuid("organization_id", nullable=False),
        _uuid("product_id", nullable=False),
        _uuid("snapshot_id", nullable=False),
        sa.Column("window_start", sa.Date, nullable=False),
        sa.Column("window_end", sa.Date, nullable=False),  # exclusive: the first day after the covered days
        sa.Column("units_sold", sa.Integer, nullable=False),  # net of returns
        sa.Column("needed_units", sa.Integer, nullable=False),
        sa.Column("recommended_qty", sa.Integer, nullable=False),
        sa.Column("stockout_days", sa.Integer, nullable=False, server_default="0"),
        sa.Column("verdict", sa.String, nullable=False),
        sa.Column("scored_on", sa.Date, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["purchase_recommendation_snapshots.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("snapshot_id", name="uq_rec_outcomes_snapshot"),
        sa.CheckConstraint("verdict IN ('right_sized', 'too_little', 'too_much', 'unclear')", name="ck_rec_outcomes_verdict"),
    )
    op.create_index("ix_rec_outcomes_org_scored", "purchase_recommendation_outcomes", ["organization_id", "scored_on"])
    _ledger_table("purchase_recommendation_outcomes")

    op.create_table(
        "forecast_week_outcomes",
        _uuid("id", primary_key=True, server_default=sa.func.gen_random_uuid()),
        _uuid("organization_id", nullable=False),
        _uuid("product_id", nullable=False),
        sa.Column("made_on", sa.Date, nullable=False),
        sa.Column("week_start", sa.Date, nullable=False),
        sa.Column("weeks_ahead", sa.Integer, nullable=False),
        sa.Column("method", sa.String, nullable=False),
        sa.Column("basis", sa.String, nullable=False, server_default="own"),
        sa.Column("engine_version", sa.String, nullable=True),
        sa.Column("forecast", sa.Numeric(12, 2), nullable=False),
        sa.Column("low", sa.Numeric(12, 2), nullable=False),
        sa.Column("high", sa.Numeric(12, 2), nullable=False),
        sa.Column("naive", sa.Numeric(12, 2), nullable=True),
        sa.Column("actual", sa.Numeric(12, 2), nullable=False),
        sa.Column("abs_error", sa.Numeric(12, 2), nullable=False),
        sa.Column("naive_abs_error", sa.Numeric(12, 2), nullable=True),
        sa.Column("in_range", sa.Boolean, nullable=False),
        sa.Column("scored_on", sa.Date, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("product_id", "made_on", "week_start", name="uq_forecast_week_outcomes"),
    )
    op.create_index("ix_forecast_week_outcomes_org_week", "forecast_week_outcomes", ["organization_id", "week_start"])
    _ledger_table("forecast_week_outcomes")

    op.create_table(
        "stockout_dismissals",
        _uuid("id", primary_key=True, server_default=sa.func.gen_random_uuid()),
        _uuid("organization_id", nullable=False),
        _uuid("product_id", nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("product_id", "start_date", "end_date", name="uq_stockout_dismissals"),
    )
    _tenant_table("stockout_dismissals")

    op.create_table(
        "demand_events",
        _uuid("id", primary_key=True, server_default=sa.func.gen_random_uuid()),
        _uuid("organization_id", nullable=False),
        _uuid("product_id", nullable=False),
        sa.Column("kind", sa.String, nullable=False),
        sa.Column("period_start", sa.Date, nullable=False),  # the Monday of the week it was detected
        sa.Column("headline", sa.String, nullable=False),
        sa.Column("details", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("acknowledged_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("notified_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("notify_status", sa.String, nullable=True),  # sent | failed | skipped
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"]),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("product_id", "kind", "period_start", name="uq_demand_events_product_kind_week"),
        sa.CheckConstraint("kind IN ('sales_surge', 'search_surge', 'trend_surge')", name="ck_demand_events_kind"),
    )
    op.create_index("ix_demand_events_org_created", "demand_events", ["organization_id", "created_at"])
    _tenant_table("demand_events")


def downgrade() -> None:
    for table in ("demand_events", "stockout_dismissals"):
        op.execute(f"REVOKE SELECT ON {table} FROM app_admin")
        op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {table} FROM app_user")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
    for table in reversed(LEDGER_TABLES):
        op.execute(f"REVOKE SELECT ON {table} FROM app_admin")
        op.execute(f"REVOKE SELECT, INSERT ON {table} FROM app_user")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
    op.drop_column("product_forecasts", "step")
    op.drop_column("product_forecasts", "basis")
    op.drop_column("product_forecasts", "engine_version")
    op.drop_column("product_forecasts", "naive_units")
