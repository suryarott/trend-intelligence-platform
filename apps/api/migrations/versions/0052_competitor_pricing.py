"""competitor pricing: a shared price cache, per-client tracking, and the client's market.

Revision ID: 0052_competitor_pricing
Revises: 0051_collector_seed_keywords
Create Date: 2026-10-04

Phase 1 of docs/COMPETITOR_PRICING_PLAN.md (design revised by the phase 0 data check,
docs/COMPETITOR_PRICING_PHASE0.md).

  merchant_search_prices  GLOBAL (no RLS). One Google Shopping search of a phrase in one
                          market: ~50 priced offers with seller names. Public market data,
                          not client data, so two clients tracking "cricket bat" in the US
                          share one paid call ($0.002). Rows are inserted 'pending' when the
                          task is posted and filled in by the poller.
  product_price_tracking  TENANT-scoped (RLS). Which products a client tracks, in which market.
                          Comparison with the client's own price is computed at read time.
  organizations           country + currency (default US / USD). Prices are never converted.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0052_competitor_pricing"
down_revision: Union[str, None] = "0051_collector_seed_keywords"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("organizations", sa.Column("country", sa.String, nullable=False, server_default="US"))
    op.add_column("organizations", sa.Column("currency", sa.String, nullable=False, server_default="USD"))

    op.create_table(
        "merchant_search_prices",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("keyword", sa.String, nullable=False),
        sa.Column("location_code", sa.Integer, nullable=False),
        sa.Column("language_code", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False),  # pending | done | failed
        sa.Column("task_id", sa.String, nullable=True),
        sa.Column("currency", sa.String, nullable=True),
        sa.Column("offers", postgresql.JSONB, nullable=True),  # [{title, price, currency, seller, listing_id, url}]
        sa.Column("offers_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=False, server_default="0"),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("captured_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_merchant_search_prices_key", "merchant_search_prices", ["keyword", "location_code", "language_code", "created_at"]
    )
    op.create_index("ix_merchant_search_prices_status", "merchant_search_prices", ["status"])
    op.execute("GRANT SELECT, INSERT, UPDATE ON merchant_search_prices TO app_user")
    op.execute("GRANT SELECT ON merchant_search_prices TO app_admin")

    op.create_table(
        "product_price_tracking",
        sa.Column(
            "product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("keyword", sa.String, nullable=False),
        sa.Column("location_code", sa.Integer, nullable=False),
        sa.Column("language_code", sa.String, nullable=False),
        sa.Column("currency", sa.String, nullable=False),
        sa.Column("frequency_days", sa.Integer, nullable=False, server_default="7"),
        sa.Column("status", sa.String, nullable=False, server_default="active"),  # active | paused
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_product_price_tracking_org", "product_price_tracking", ["organization_id"])
    op.execute("ALTER TABLE product_price_tracking ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE product_price_tracking FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON product_price_tracking
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON product_price_tracking TO app_user")
    op.execute("GRANT SELECT ON product_price_tracking TO app_admin")


def downgrade() -> None:
    op.execute("REVOKE SELECT ON product_price_tracking FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE, DELETE ON product_price_tracking FROM app_user")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON product_price_tracking")
    op.drop_index("ix_product_price_tracking_org", table_name="product_price_tracking")
    op.drop_table("product_price_tracking")
    op.execute("REVOKE SELECT ON merchant_search_prices FROM app_admin")
    op.execute("REVOKE SELECT, INSERT, UPDATE ON merchant_search_prices FROM app_user")
    op.drop_index("ix_merchant_search_prices_status", table_name="merchant_search_prices")
    op.drop_index("ix_merchant_search_prices_key", table_name="merchant_search_prices")
    op.drop_table("merchant_search_prices")
    op.drop_column("organizations", "currency")
    op.drop_column("organizations", "country")
