"""product_inventory, purchase_recommendations + scoring_rules v3
(Addendum §42: Inventory-Aware Purchase Recommendations)

Revision ID: 0023_purchase_recommendations
Revises: 0022_dataforseo_keywords_source
Create Date: 2026-09-16

Publishes scoring_rules v3 rather than editing v2's params_json in place
— same BR-018 reasoning as migration 0011's v2: v2 never had purchase-
quantity weights, so adding them is a new-version change, not an
in-place edit. Every section v2 already had (trend_strength,
client_relevance, opportunity, confidence, recommendation_thresholds)
is carried forward byte-for-byte from migration 0011's
SCORING_RULES_V2_PARAMS; only "purchase_recommendation" is new.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0023_purchase_recommendations"
down_revision: Union[str, None] = "0022_dataforseo_keywords_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"

# v2's sections, unchanged (migration 0011) + the new §42.2 section.
SCORING_RULES_V3_PARAMS = {
    "trend_strength": {
        "velocity": 0.30,
        "persistence": 0.20,
        "source_confirmation": 0.20,
        "commercial_intent": 0.15,
        "novelty": 0.10,
        "volatility_penalty": -0.15,
    },
    "client_relevance": {
        "product_semantic_fit": 0.35,
        "audience_overlap": 0.20,
        "category_coverage": 0.15,
        "geography_fit": 0.15,
        "price_position_fit": 0.15,
        "brand_constraint_penalty": -0.50,
    },
    "opportunity": {
        "timing_multiplier": {
            "EMERGING": 1.05,
            "ACCELERATING": 1.15,
            "PEAK": 0.85,
            "DECLINING": 0.50,
            "DORMANT": 0.20,
        },
        "commercial_potential_weight": 0.10,
        "saturation_penalty_weight": 0.20,
    },
    "confidence": {
        "source_confirmation": 0.25,
        "signal_recency": 0.20,
        "classification_confidence": 0.20,
        "profile_completeness": 0.15,
        "historical_accuracy": 0.20,
    },
    "recommendation_thresholds": {
        "confidence_gate": 40,
        "opportunity_act_now": 75,
        "opportunity_test_or_market": 55,
        "opportunity_monitor_floor": 30,
        "declining_relevance_recurrence_watch": 80,
    },
    # §42.2's exact weights. band_uplift keys are strings ("80"/"55"/"30")
    # since JSON object keys can't be numeric — app/tasks/purchase_recommendation.py
    # threshold-matches against these rather than dict-keying by the
    # opportunity score itself.
    "purchase_recommendation": {
        "band_uplift": {"80": 1.6, "55": 1.3, "30": 1.1, "default": 1.0},
        "lifecycle_adjustment": {
            "EMERGING": 1.0,
            "ACCELERATING": 1.15,
            "PEAK": 0.9,
            "DECLINING": 0.6,
            "DORMANT": 0.4,
        },
        "trend_window_weeks": 8,
        "trend_driven_threshold": 1.05,
    },
}


def _create_tenant_rls(table: str) -> None:
    """Same pattern as every tenant table since migration 0004's fix —
    NULLIF guards against a pooled connection's custom GUC resetting to
    '' instead of NULL, not just "never set".
    """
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
    # --- product_inventory: tenant-scoped, one row per product (§42.1) ------
    op.create_table(
        "product_inventory",
        sa.Column(
            "product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), primary_key=True
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("current_stock", sa.Integer, nullable=True),
        sa.Column("avg_weekly_sell_through", sa.Numeric, nullable=True),
        sa.Column("lead_time_days", sa.Integer, nullable=True),
        sa.Column("safety_stock_days", sa.Integer, nullable=False, server_default="14"),
        sa.Column("moq", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_product_inventory_organization_id", "product_inventory", ["organization_id"])
    _create_tenant_rls("product_inventory")

    # --- purchase_recommendations: tenant-scoped, one row per (product, trend)
    # active mapping plus one routine row (trend_id NULL) per product with
    # no active mapping (§42.5). -------------------------------------------
    op.create_table(
        "purchase_recommendations",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=True),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("demand_uplift_multiplier", sa.Numeric, nullable=False),
        sa.Column("projected_demand_units", sa.Integer, nullable=False),
        sa.Column("safety_stock_units", sa.Integer, nullable=False),
        sa.Column("recommended_qty", sa.Integer, nullable=False),
        sa.Column("risk_level", sa.String, nullable=False),  # CRITICAL | WARNING | OK
        sa.Column("trend_driven", sa.Boolean, nullable=False),
        sa.Column("scoring_rules_version", sa.String, nullable=False),
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("product_id", "trend_id", name="uq_purchase_recommendations_product_trend"),
    )
    op.create_index("ix_purchase_recommendations_organization_id", "purchase_recommendations", ["organization_id"])
    op.create_index("ix_purchase_recommendations_product_id", "purchase_recommendations", ["product_id"])
    _create_tenant_rls("purchase_recommendations")

    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON product_inventory, purchase_recommendations TO {APP_ROLE}"
    )

    op.execute("UPDATE scoring_rules SET active = false WHERE version = 'v2'")
    op.execute(
        sa.text(
            "INSERT INTO scoring_rules (version, params_json, active, published_at) "
            "VALUES ('v3', CAST(:params AS jsonb), true, now())"
        ).bindparams(params=json.dumps(SCORING_RULES_V3_PARAMS))
    )


def downgrade() -> None:
    op.execute("DELETE FROM scoring_rules WHERE version = 'v3'")
    op.execute("UPDATE scoring_rules SET active = true WHERE version = 'v2'")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON purchase_recommendations")
    op.drop_table("purchase_recommendations")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON product_inventory")
    op.drop_table("product_inventory")
