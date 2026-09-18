"""Forecasting engine — sales_uploads, sales_history, product_demand_signals,
category_demand_signals, forecast_rules, forecast_outcomes + the
app_forecasting role.

Revision ID: 0024_forecasting_engine
Revises: 0023_purchase_recommendations
Create Date: 2026-09-17

Sprint 11 (docs/FORECASTING_ENGINE_PLAN.md) — foundations only. This
migration creates the schema and the new service's role; no forecasting
math runs yet (that's Sprint 12's `forecast_rules` v1 formula) and this
migration does NOT insert an initial forecast_rules row — unlike migration
0023's scoring_rules v3, there is no formula to publish yet, so the table
ships genuinely empty rather than seeded with a placeholder.

Two different table shapes here, deliberately:
  - sales_uploads, sales_history, product_demand_signals, forecast_outcomes
    are tenant-scoped (RLS, via the same `_create_tenant_rls` helper
    migration 0023 introduced) — a seller's own sales figures and the
    signals computed against their own catalog are unambiguously that
    org's data.
  - category_demand_signals and forecast_rules are platform-wide, same
    reasoning as `trends`/`scoring_rules`: "how popular is Fitness/Wellness
    right now" and "what do the formula's weights say" are not any one
    org's data.

app_forecasting (new role, same "least privilege" pattern as app_ingestion
in migration 0017) gets INSERT+SELECT only on the three tables the new
`apps/forecasting-engine` service actually writes
(product_demand_signals, category_demand_signals, forecast_outcomes), and
SELECT-only on everything it needs to read as input signal (trends,
trend_metrics, trend_relevance_scores, opportunities,
trend_product_mapping, products, forecast_rules, sales_history). It
cannot touch sales_uploads/sales_history writes at all — those stay
app_user-only, via the CSV-upload endpoint (app/routers/sales.py) and,
later, the Shopify connector (Sprint 13) — the forecasting engine is a
reader of sales data, never a writer of it.

Note for Sprint 12's job implementation: app_forecasting is NOT granted
BYPASSRLS (same restraint as app_ingestion), so any batch job that writes
product_demand_signals/forecast_outcomes across multiple orgs must
SET LOCAL app.current_org per org before that org's writes, exactly like
every other cross-org job in this codebase (app/db.py::set_tenant) — a
blanket bypass here would be a real regression against BR-009's
defense-in-depth, not a shortcut worth taking for one service's
convenience.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0024_forecasting_engine"
down_revision: Union[str, None] = "0023_purchase_recommendations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"
FORECASTING_ROLE = "app_forecasting"
FORECASTING_ROLE_PASSWORD = "app_forecasting_local_pw"  # local-dev-only, see migration 0001's same note


def _create_tenant_rls(table: str) -> None:
    """Copied verbatim from migration 0023 — same NULLIF guard against a
    pooled connection's custom GUC resetting to '' instead of NULL."""
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY tenant_isolation ON {table}
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )


def upgrade() -> None:
    # --- products.sku: §10's "SKU / external ID" field, never actually
    # added to the schema before now (Product had only `external_id`, the
    # Shopify product id, and no seller-facing SKU at all). Needed here
    # specifically so sales_history rows can be matched to a catalog
    # product by SKU (app/tasks/sales.py) — added alongside sales_history
    # rather than as an unrelated drive-by change, since it has no other
    # consumer yet. Nullable/optional, same as §10 specifies.
    op.add_column("products", sa.Column("sku", sa.String, nullable=True))
    op.create_index("ix_products_organization_id_sku", "products", ["organization_id", "sku"])

    # --- sales_uploads: tenant-scoped, one row per CSV upload attempt ------
    # Same shape as catalog_uploads (migration for Sprint 1-2) — row-level
    # error reporting, not all-or-nothing.
    op.create_table(
        "sales_uploads",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("filename", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="pending"),  # pending|processing|completed|failed
        sa.Column("total_rows", sa.Integer, nullable=True),
        sa.Column("success_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("error_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("errors", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("completed_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    op.create_index("ix_sales_uploads_organization_id", "sales_uploads", ["organization_id"])
    _create_tenant_rls("sales_uploads")

    # --- sales_history: tenant-scoped, one row per (product, day, channel) -
    # product_id/sku both kept: sku is what the seller's CSV actually names;
    # product_id is resolved by matching against products.sku/name at parse
    # time and stays NULL if no match is found yet (BR-014-style graceful
    # degradation — a row for a SKU not yet in the catalog is still kept,
    # not dropped, so a later catalog upload can be backfilled against it).
    # No uniqueness constraint yet — real dedup (duplicate orders, same SKU
    # uploaded twice under different channels) is Sprint 15's data-quality
    # checkpoint, not assumed solved here.
    op.create_table(
        "sales_history",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=True),
        sa.Column("sku", sa.String, nullable=True),
        sa.Column("sale_date", sa.Date, nullable=False),
        sa.Column("units_sold", sa.Integer, nullable=False),
        sa.Column("revenue", sa.Numeric, nullable=True),
        sa.Column("discount", sa.Numeric, nullable=True),
        sa.Column("sales_channel", sa.String, nullable=True),
        # 'csv_upload' | 'shopify' (Sprint 13) — same provenance idiom as products.source.
        sa.Column("source", sa.String, nullable=False, server_default="csv_upload"),
        sa.Column("upload_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sales_uploads.id"), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_sales_history_organization_id", "sales_history", ["organization_id"])
    op.create_index("ix_sales_history_product_id_sale_date", "sales_history", ["product_id", "sale_date"])
    _create_tenant_rls("sales_history")

    # --- product_demand_signals: tenant-scoped, one row per (product, trend)
    # pair — same upsert-friendly natural key as purchase_recommendations
    # (migration 0023). trend_id NULL covers the category-level and
    # neutral-prior cold-start fallback rows (§2 of the plan doc);
    # signal_level records which fallback tier actually produced the row,
    # so the UI can label it honestly rather than presenting a
    # category-level estimate as if it were product-specific. No row is
    # inserted by this migration — Sprint 12's job is the first writer.
    op.create_table(
        "product_demand_signals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=True),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("demand_signal", sa.Numeric, nullable=False),  # 0-100, §3.2's DemandSignal formula
        # 'product' | 'category' | 'neutral_prior' — the cold-start fallback
        # chain (§2): which level actually produced this row.
        sa.Column("signal_level", sa.String, nullable=False),
        # Evidence breakdown — BR-017: never a bare number with no context.
        sa.Column("opportunity_contribution", sa.Numeric, nullable=True),
        sa.Column("search_volume_contribution", sa.Numeric, nullable=True),
        sa.Column("category_contribution", sa.Numeric, nullable=True),
        sa.Column("lifecycle_contribution", sa.Numeric, nullable=True),
        sa.Column("confidence", sa.Numeric, nullable=True),  # Sprint 12's confidence gate (open item)
        sa.Column("forecast_rules_version", sa.String, nullable=False),
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "trend_id", name="uq_product_demand_signals_product_trend"),
    )
    op.create_index("ix_product_demand_signals_organization_id", "product_demand_signals", ["organization_id"])
    op.create_index("ix_product_demand_signals_product_id", "product_demand_signals", ["product_id"])
    _create_tenant_rls("product_demand_signals")

    # --- category_demand_signals: platform-wide, one row per (category, run)
    # — a category's popularity is a market signal, not any one org's data,
    # same reasoning as `trends`/`trend_metrics`. Sprint 12's weekly rollup
    # job is the first writer; this migration only creates the shape.
    op.create_table(
        "category_demand_signals",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("category", sa.String, nullable=False),
        sa.Column("popularity_score", sa.Numeric, nullable=True),  # 0-100
        sa.Column("trend_velocity_contribution", sa.Numeric, nullable=True),
        sa.Column("search_volume_contribution", sa.Numeric, nullable=True),
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_category_demand_signals_category", "category_demand_signals", ["category"])

    # --- forecast_rules: platform-wide, versioned exactly like scoring_rules
    # (BR-018) — immutable once active, a new version row for any change.
    # Ships empty: Sprint 12 publishes v1, this migration does not.
    op.create_table(
        "forecast_rules",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column("version", sa.String, nullable=False, unique=True),
        sa.Column("params_json", postgresql.JSONB, nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
    )

    # --- forecast_outcomes: tenant-scoped — mirrors the (never-built, per
    # README's own Known Gaps) `outcomes`/BR-010 shape the source spec
    # describes, but for forecasting rather than opportunity feedback. This
    # is the FIRST real implementation of that feedback-learning pattern in
    # this codebase, not a copy of an existing table — Sprint 13 begins
    # writing to it once any org crosses the sales-history threshold;
    # empty until then.
    op.create_table(
        "forecast_outcomes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.func.gen_random_uuid()),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=False),
        sa.Column(
            "product_demand_signal_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("product_demand_signals.id"),
            nullable=True,
        ),
        sa.Column("predicted_signal", sa.Numeric, nullable=True),
        sa.Column("actual_units_sold", sa.Integer, nullable=True),
        sa.Column("period_start", sa.Date, nullable=False),
        sa.Column("period_end", sa.Date, nullable=False),
        sa.Column("forecast_rules_version", sa.String, nullable=True),
        sa.Column("recorded_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_forecast_outcomes_organization_id", "forecast_outcomes", ["organization_id"])
    _create_tenant_rls("forecast_outcomes")

    # --- grants ------------------------------------------------------------
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON "
        f"sales_uploads, sales_history, product_demand_signals, category_demand_signals, "
        f"forecast_rules, forecast_outcomes TO {APP_ROLE}"
    )

    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{FORECASTING_ROLE}') THEN
                CREATE ROLE {FORECASTING_ROLE} LOGIN PASSWORD '{FORECASTING_ROLE_PASSWORD}';
            END IF;
        END
        $$;
        """
    )
    op.execute(
        f"GRANT INSERT, SELECT ON product_demand_signals, category_demand_signals, forecast_outcomes "
        f"TO {FORECASTING_ROLE}"
    )
    op.execute(
        f"GRANT SELECT ON trends, trend_metrics, trend_relevance_scores, opportunities, "
        f"trend_product_mapping, products, forecast_rules, sales_history TO {FORECASTING_ROLE}"
    )


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON trends, trend_metrics, trend_relevance_scores, opportunities, "
               f"trend_product_mapping, products, forecast_rules, sales_history FROM {FORECASTING_ROLE}")
    op.execute(
        f"REVOKE INSERT, SELECT ON product_demand_signals, category_demand_signals, forecast_outcomes "
        f"FROM {FORECASTING_ROLE}"
    )
    op.execute(f"DROP ROLE IF EXISTS {FORECASTING_ROLE}")

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON forecast_outcomes")
    op.drop_table("forecast_outcomes")
    op.drop_table("forecast_rules")
    op.drop_table("category_demand_signals")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON product_demand_signals")
    op.drop_table("product_demand_signals")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sales_history")
    op.drop_table("sales_history")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON sales_uploads")
    op.drop_table("sales_uploads")

    op.drop_index("ix_products_organization_id_sku", table_name="products")
    op.drop_column("products", "sku")
