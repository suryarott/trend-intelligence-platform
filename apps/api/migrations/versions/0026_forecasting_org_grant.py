"""Grant app_forecasting SELECT on organizations.

Revision ID: 0026_forecasting_org_grant
Revises: 0025_forecasting_v1
Create Date: 2026-09-18

Real gap found while testing Sprint 12's demand-signal job: it needs to
discover which orgs exist before it can loop over them (same pattern as
apps/api's own purchase_recommendation.py::_compute_all_orgs querying
Organization.id first). `products` can't serve that purpose instead —
it's RLS-protected and FORCE ROW LEVEL SECURITY means even `SELECT
DISTINCT organization_id FROM products` returns zero rows for any
non-BYPASSRLS role with no `app.current_org` set yet, which is exactly
the chicken-and-egg app_forecasting is in before it knows which org to
scope to. `organizations` itself carries no RLS policy (module docstring,
apps/api/app/models.py) — it's the platform-wide root, not tenant data —
so granting SELECT on it, and only it, doesn't touch BR-009's isolation
guarantee at all.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0026_forecasting_org_grant"
down_revision: Union[str, None] = "0025_forecasting_v1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FORECASTING_ROLE = "app_forecasting"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ON organizations TO {FORECASTING_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON organizations FROM {FORECASTING_ROLE}")
