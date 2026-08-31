"""opportunities, recommendations + raw_signals.mentions_brand_launch +
scoring_rules v2 (Sprint 7: opportunity, confidence & the BRE)

Revision ID: 0011_opportunity_recommendation
Revises: 0010_relevance_formula_inputs
Create Date: 2026-09-04

Publishes scoring_rules v2 rather than editing v1's params_json in place
— BR-018 is explicit: "every published scoring_rules version is
immutable once active; changes create a new version." v1 only ever
scored Sprint 5-6's TrendStrength/ClientRelevance; this migration adds
the Opportunity/Confidence weights and the §22 decision thresholds v1
never had, which is exactly the kind of change BR-018 says gets a new
version, not an in-place edit — including this early, before any real
recommendation depends on v1, is what actually proves the versioning
mechanism works rather than asserting it does.
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0011_opportunity_recommendation"
down_revision: Union[str, None] = "0010_relevance_formula_inputs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

APP_ROLE = "app_user"

# v1's trend_strength/client_relevance weights, carried over unchanged
# (§18/§19's own stated values — see migration 0009), plus the new
# sections this migration adds.
SCORING_RULES_V2_PARAMS = {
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
    # §20's exact formula: base * timing_multiplier * (1 + commercial_potential_weight
    # * commercial_potential) * (1 - saturation_penalty_weight * saturation_penalty).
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
    # §21's exact weights.
    "confidence": {
        "source_confirmation": 0.25,
        "signal_recency": 0.20,
        "classification_confidence": 0.20,
        "profile_completeness": 0.15,
        "historical_accuracy": 0.20,
    },
    # §22's decision table, as literal numbers (BR-007: "any change to
    # thresholds requires a new scoring_rules version, never an inline
    # exception").
    "recommendation_thresholds": {
        "confidence_gate": 40,
        "opportunity_act_now": 75,
        "opportunity_test_or_market": 55,
        "opportunity_monitor_floor": 30,
        "declining_relevance_recurrence_watch": 80,
    },
}


def upgrade() -> None:
    op.add_column("raw_signals", sa.Column("mentions_brand_launch", sa.Boolean, nullable=True))

    op.create_table(
        "opportunities",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "trend_relevance_score_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("trend_relevance_scores.id"),
            nullable=False,
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("trend_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trends.id"), nullable=False),
        sa.Column("action", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False, server_default="active"),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_opportunities_org_status", "opportunities", ["organization_id", "status"])

    op.execute("ALTER TABLE opportunities ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE opportunities FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON opportunities
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )

    op.create_table(
        "recommendations",
        sa.Column(
            "id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")
        ),
        sa.Column(
            "opportunity_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("opportunities.id"), nullable=False
        ),
        sa.Column(
            "organization_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("organizations.id"), nullable=False
        ),
        sa.Column("explanation_json", postgresql.JSONB, nullable=False),
        sa.Column("evidence_refs", postgresql.ARRAY(postgresql.UUID(as_uuid=True)), nullable=True),
        sa.Column("risks", postgresql.ARRAY(sa.String), nullable=True),
        sa.Column("generated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_recommendations_organization_id", "recommendations", ["organization_id"])

    op.execute("ALTER TABLE recommendations ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE recommendations FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_isolation ON recommendations
        USING (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        WITH CHECK (organization_id = NULLIF(current_setting('app.current_org', true), '')::uuid)
        """
    )

    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON opportunities, recommendations TO {APP_ROLE}")

    op.execute("UPDATE scoring_rules SET active = false WHERE version = 'v1'")
    op.execute(
        sa.text(
            "INSERT INTO scoring_rules (version, params_json, active, published_at) "
            "VALUES ('v2', CAST(:params AS jsonb), true, now())"
        ).bindparams(params=json.dumps(SCORING_RULES_V2_PARAMS))
    )


def downgrade() -> None:
    op.execute("DELETE FROM scoring_rules WHERE version = 'v2'")
    op.execute("UPDATE scoring_rules SET active = true WHERE version = 'v1'")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON recommendations")
    op.drop_table("recommendations")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON opportunities")
    op.drop_table("opportunities")
    op.drop_column("raw_signals", "mentions_brand_launch")
