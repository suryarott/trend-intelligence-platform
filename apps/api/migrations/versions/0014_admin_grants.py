"""Extend app_admin's SELECT grants — Admin Rules/Scoring Management's
[Simulate] (§27.22) needs to re-run the real Sprint 5-6 TrendStrength/
ClientRelevance formulas across arbitrary (trend, org) pairs, which reads
trend_relevance_scores and trend_product_mapping (both RLS-protected,
tenant-scoped) plus trends/trend_metrics/raw_signals (platform-wide, but
app_admin still needs an explicit GRANT regardless of RLS — BYPASSRLS
only bypasses row-security policies, not ordinary table privileges).

Revision ID: 0014_admin_grants
Revises: 0013_admin
Create Date: 2026-09-08

Still SELECT-only — simulate never writes anything (see
app/routers/admin_scoring_rules.py's module docstring); this migration
only widens what app_admin can READ, not what it can do.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0014_admin_grants"
down_revision: Union[str, None] = "0013_admin"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADMIN_ROLE = "app_admin"


def upgrade() -> None:
    op.execute(
        f"GRANT SELECT ON trend_relevance_scores, trend_product_mapping, trends, trend_metrics, raw_signals "
        f"TO {ADMIN_ROLE}"
    )


def downgrade() -> None:
    op.execute(
        f"REVOKE SELECT ON trend_relevance_scores, trend_product_mapping, trends, trend_metrics, raw_signals "
        f"FROM {ADMIN_ROLE}"
    )
