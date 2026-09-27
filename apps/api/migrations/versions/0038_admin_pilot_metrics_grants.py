"""Let app_admin read opportunities and opportunity_feedback, for the
pilot-metrics report (app/routers/admin_pilot_metrics.py).

Revision ID: 0038_admin_pilot_metrics_grants
Revises: 0037_signal_evidence
Create Date: 2026-09-27

Precision@10 and adoption are the pilot's two success targets
(docs/PILOT_RUNBOOK.md). Both are per-org ratios over every client org at
once, which no RLS-scoped app_user session can compute. Same pattern as
migrations 0014/0028: SELECT only, for exactly the tables the report reads.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0038_admin_pilot_metrics_grants"
down_revision: Union[str, None] = "0037_signal_evidence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ADMIN_ROLE = "app_admin"


def upgrade() -> None:
    op.execute(f"GRANT SELECT ON opportunities, opportunity_feedback TO {ADMIN_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE SELECT ON opportunities, opportunity_feedback FROM {ADMIN_ROLE}")
