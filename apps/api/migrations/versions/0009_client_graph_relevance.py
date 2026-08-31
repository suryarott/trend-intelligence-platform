"""trend_metrics, trend_lifecycle_events, client_graph_versions,
trend_product_mapping, scoring_rules, trend_relevance_scores
(Sprint 5-6: client graph & strength/relevance)

Revision ID: 0009_client_graph_relevance
Revises: 0008_trend_spec_alignment
Create Date: 2026-09-02

trend_metrics/trend_lifecycle_events are platform-wide, no RLS — same
reasoning as trends/raw_signals (app/models.py's module docstring).
client_graph_versions/trend_product_mapping/trend_relevance_scores ARE
tenant-scoped: each row is unambiguously one org's data, even though the
trend side of the relationship is platform-wide. trend_product_mapping's
organization_id is denormalized from product.organization_id (the source
document's own §30.2 schema omits it) specifically so RLS can protect it
directly, matching this codebase's established BR-009 pattern rather than
relying on a join through products as the only protection.

Also seeds the initial scoring_rules version ('v1', active) with §18/§19's
exact published weights — BR-018 requires every scoring computation to be
tagged with the version that produced it, so there has to be a v1 to tag
against from the start, not an empty table a job discovers has nothing
active.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0009_client_graph_relevance"
down_revision: Union[str, None] = "0008_trend_spec_alignment"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"

# §18/§19's own stated initial weights — not guessed, not rounded.
SCORING_RULES_V1_PARAMS = {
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
    # --- platform-wide: trend_metrics, trend_lifecycle_events -------------
    op.create_table(
        "trend_metrics",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column("period_date", sa.Date, nullable=False),
        sa.Column("signal_volume", sa.Integer, nullable=False),
        sa.Column("velocity", sa.Float, nullable=True),
        sa.Column("acceleration", sa.Float, nullable=True),
        sa.Column("source_breadth", sa.Integer, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("trend_id", "period_date", name="uq_trend_metrics_trend_period"),
    )
    op.create_index("ix_trend_metrics_trend_id", "trend_metrics", ["trend_id"])

    op.create_table(
        "trend_lifecycle_events",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column("stage", sa.String, nullable=False),
        sa.Column("changed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index(
        "ix_trend_lifecycle_events_trend_changed", "trend_lifecycle_events", ["trend_id", "changed_at"]
    )

    # --- new Trend columns (§15, §17) --------------------------------------
    op.add_column("trends", sa.Column("lifecycle_stage", sa.String, nullable=True))
    op.add_column("trends", sa.Column("is_seasonal", sa.Boolean, nullable=False, server_default="false"))
    op.add_column("trends", sa.Column("attributes", postgresql.JSONB, nullable=True))

    # --- new Product column (§17 step 2's semantic_sim input) --------------
    op.add_column("products", sa.Column("description_embedding", Vector(384), nullable=True))

    # --- tenant-scoped: client_graph_versions ------------------------------
    op.create_table(
        "client_graph_versions",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("audience_embedding", Vector(384), nullable=True),
        sa.Column("geography", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("price_position", sa.String, nullable=True),
        sa.Column("brand_constraints", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("categories_snapshot", postgresql.JSONB, nullable=False),
        sa.Column("is_current", sa.Boolean, nullable=False, server_default="true"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_client_graph_versions_organization_id", "client_graph_versions", ["organization_id"])
    _create_tenant_rls("client_graph_versions")

    # --- tenant-scoped: trend_product_mapping ------------------------------
    op.create_table(
        "trend_product_mapping",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("products.id"), nullable=False),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("match_score", sa.Float, nullable=False),
        sa.Column("semantic_sim", sa.Float, nullable=False),
        sa.Column("attribute_overlap", sa.Float, nullable=False),
        sa.Column("category_match", sa.Float, nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("trend_id", "product_id", name="uq_trend_product_mapping"),
    )
    op.create_index("ix_trend_product_mapping_product_id", "trend_product_mapping", ["product_id"])
    op.create_index("ix_trend_product_mapping_organization_id", "trend_product_mapping", ["organization_id"])
    _create_tenant_rls("trend_product_mapping")

    # --- platform-wide: scoring_rules ---------------------------------------
    op.create_table(
        "scoring_rules",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("version", sa.String, nullable=False, unique=True),
        sa.Column("params_json", postgresql.JSONB, nullable=False),
        sa.Column("active", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("published_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.execute(
        sa.text(
            "INSERT INTO scoring_rules (version, params_json, active, published_at) "
            "VALUES ('v1', CAST(:params AS jsonb), true, now())"
        ).bindparams(params=json.dumps(SCORING_RULES_V1_PARAMS))
    )

    # --- tenant-scoped: trend_relevance_scores -----------------------------
    op.create_table(
        "trend_relevance_scores",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("trend_strength", sa.Float, nullable=False),
        sa.Column("client_relevance", sa.Float, nullable=False),
        sa.Column("opportunity", sa.Float, nullable=True),
        sa.Column("confidence", sa.Float, nullable=True),
        sa.Column("lifecycle_stage", sa.String, nullable=True),
        sa.Column("scoring_rules_version", sa.String, nullable=False),
        sa.Column("computed_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint(
            "trend_id", "organization_id", "computed_at", name="uq_trend_relevance_scores_trend_org_time"
        ),
    )
    op.create_index(
        "ix_trend_relevance_scores_org_trend", "trend_relevance_scores", ["organization_id", "trend_id"]
    )
    _create_tenant_rls("trend_relevance_scores")

    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON trend_metrics, trend_lifecycle_events, "
        f"client_graph_versions, trend_product_mapping, scoring_rules, trend_relevance_scores "
        f"TO {APP_ROLE}"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON trend_relevance_scores")
    op.drop_table("trend_relevance_scores")
    op.drop_table("scoring_rules")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON trend_product_mapping")
    op.drop_table("trend_product_mapping")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON client_graph_versions")
    op.drop_table("client_graph_versions")
    op.drop_column("products", "description_embedding")
    op.drop_column("trends", "attributes")
    op.drop_column("trends", "is_seasonal")
    op.drop_column("trends", "lifecycle_stage")
    op.drop_table("trend_lifecycle_events")
    op.drop_table("trend_metrics")
