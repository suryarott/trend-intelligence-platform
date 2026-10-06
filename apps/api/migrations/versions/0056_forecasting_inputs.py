"""forecasting from the client's own sales: returns, promotions, stockouts, saved forecasts, buy-list overrides.

Revision ID: 0056_forecasting_inputs
Revises: 0054_news_categories
Create Date: 2026-10-05

Built from docs/ARTICLE_GAP_ANALYSIS.md (the LatentView demand-forecasting article compared with the product).

  sales_history.returned_units, .promo   what the forecast needs to read demand cleanly: units sent back are not
                                          demand, and a promotion week is not the product's normal rate.
  product_stockouts                       days a product was out of stock (sales are 0 because there was nothing to
                                          sell, not because nobody wanted it). Entered by the client.
  product_forecasts                       the weekly forecast saved each Monday, so a week can later be compared with
                                          what actually sold (forecast vs actual).
  purchase_overrides                      a client changing a recommended order quantity, with the reason, so we can
                                          later say whether overrides beat the recommendation.
  purchase_recommendations.rate_source    'typed' (the weekly rate the client entered) or 'sales' (computed from their
                                          orders), and weekly_rate: the rate used.
  scoring_rules v3.1 (draft only)         purchase_recommendation.prefer_sales_rate = true. Without a typed rate the
                                          sales rate is always used; with both, only a published rule version that
                                          carries the flag prefers the sales rate (BR-018: published versions are immutable).

Numbering note: migration 0055 is being built on the branch feature/apify-weekly-counters (not merged when this was
written). Whichever of the two merges second must set its down_revision to the other.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0056_forecasting_inputs"
down_revision: Union[str, None] = "0054_news_categories"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TENANT_POLICY = """
    CREATE POLICY tenant_isolation ON {table}
    USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
    WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
"""


def _tenant_table(name: str) -> None:
    op.execute(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {name} FORCE ROW LEVEL SECURITY")
    op.execute(TENANT_POLICY.format(table=name))
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {name} TO app_user")
    op.execute(f"GRANT SELECT ON {name} TO app_admin")


def upgrade() -> None:
    op.add_column("sales_history", sa.Column("returned_units", sa.Integer, nullable=True))
    op.add_column("sales_history", sa.Column("promo", sa.String, nullable=True))

    op.create_table(
        "product_stockouts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("start_date", sa.Date, nullable=False),
        sa.Column("end_date", sa.Date, nullable=True),  # NULL = still out of stock
        sa.Column("note", sa.String, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_product_stockouts_product", "product_stockouts", ["product_id", "start_date"])
    _tenant_table("product_stockouts")

    op.create_table(
        "product_forecasts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("made_on", sa.Date, nullable=False),  # the Monday the forecast was made
        sa.Column("week_start", sa.Date, nullable=False),  # the Monday of the week it is about
        sa.Column("units", sa.Numeric(12, 2), nullable=False),
        sa.Column("low", sa.Numeric(12, 2), nullable=False),
        sa.Column("high", sa.Numeric(12, 2), nullable=False),
        sa.Column("method", sa.String, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("product_id", "made_on", "week_start", name="uq_product_forecasts_made_week"),
    )
    op.create_index("ix_product_forecasts_org_week", "product_forecasts", ["organization_id", "week_start"])
    _tenant_table("product_forecasts")

    op.create_table(
        "purchase_overrides",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recommended_qty", sa.Integer, nullable=False),
        sa.Column("override_qty", sa.Integer, nullable=False),
        sa.Column("reason", sa.String, nullable=False),
        sa.Column("stock_at_decision", sa.Integer, nullable=False),
        sa.Column("safety_stock_units", sa.Integer, nullable=False),
        sa.Column("horizon_days", sa.Integer, nullable=False),  # lead time + cover window: what the order has to cover
        sa.Column("decided_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_purchase_overrides_org_created", "purchase_overrides", ["organization_id", "created_at"])
    _tenant_table("purchase_overrides")

    op.add_column("purchase_recommendations", sa.Column("rate_source", sa.String, nullable=False, server_default="typed"))
    op.add_column("purchase_recommendations", sa.Column("weekly_rate", sa.Numeric(12, 2), nullable=True))

    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = jsonb_set(params_json, '{purchase_recommendation,prefer_sales_rate}', 'true') "
        "WHERE version = 'v3.1' AND active = false"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "UPDATE scoring_rules SET params_json = params_json #- '{purchase_recommendation,prefer_sales_rate}' "
        "WHERE version = 'v3.1' AND active = false"
    ))
    op.drop_column("purchase_recommendations", "weekly_rate")
    op.drop_column("purchase_recommendations", "rate_source")
    for table in ("purchase_overrides", "product_forecasts", "product_stockouts"):
        op.execute(f"REVOKE SELECT ON {table} FROM app_admin")
        op.execute(f"REVOKE SELECT, INSERT, UPDATE, DELETE ON {table} FROM app_user")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
        op.drop_table(table)
    op.drop_column("sales_history", "promo")
    op.drop_column("sales_history", "returned_units")
