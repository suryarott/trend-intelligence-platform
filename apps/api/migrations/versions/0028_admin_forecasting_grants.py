"""Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — admin tooling grants.

Revision ID: 0028_admin_forecasting_grants
Revises: 0027_sales_history_external_id
Create Date: 2026-09-18

Two gaps found while building Sprint 14, same "grant exactly what the new
read/write path needs, nothing more" discipline as migration 0014
(app_admin's original widening for the scoring-rules Simulate feature):

  - app_admin (BYPASSRLS, SELECT-only — migration 0013) has no grant on
    sales_history/forecast_outcomes/product_demand_signals yet. The new
    data-sufficiency-by-org admin panel needs a genuinely cross-tenant
    read across all three (same "no single app_user session could ever
    see this" reasoning as admin_organizations.py's own product-count
    query) — migration 0014's exact pattern, applied to three tables
    that didn't exist yet when it was written.
  - app_forecasting (migration 0024) has no grant on job_runs at all.
    Sprint 14 wires apps/forecasting-engine's three jobs into the SAME
    shared job_runs table apps/api's own track_job() writes (job_runs is
    platform-wide, no RLS, no per-service ownership — app/models.py's own
    "a job run isn't any one org's data" framing applies regardless of
    which service produced it), so Admin Monitoring's existing
    "one row per job_name" query needs no changes at all to show the new
    service's jobs.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0028_admin_forecasting_grants"
down_revision: Union[str, None] = "0027_sales_history_external_id"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADMIN_ROLE = "app_admin"
FORECASTING_ROLE = "app_forecasting"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ON sales_history, forecast_outcomes, product_demand_signals TO {ADMIN_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON job_runs TO {FORECASTING_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT, INSERT, UPDATE ON job_runs FROM {FORECASTING_ROLE}")
    op.execute(f"REVOKE SELECT ON sales_history, forecast_outcomes, product_demand_signals FROM {ADMIN_ROLE}")
