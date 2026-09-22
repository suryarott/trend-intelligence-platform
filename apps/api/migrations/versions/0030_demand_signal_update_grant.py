"""Grant UPDATE on product_demand_signals to app_forecasting — a real bug
found live, not a preemptive hardening pass.

Revision ID: 0030_demand_signal_update_grant
Revises: 0029_trend_novelty_score
Create Date: 2026-09-21

migration 0024 granted app_forecasting only INSERT, SELECT on
product_demand_signals — reasonable-looking at the time, since
category_demand_signals and forecast_outcomes (granted the same two verbs
in that same statement) really are insert-only history tables. But
app/jobs/demand_signal.py::_upsert_signal is a manual SELECT-then-
UPDATE-or-INSERT against product_demand_signals specifically (one row per
(product, trend), re-computed every run — see that function's own
docstring on why it's not `ON CONFLICT`), so any run after the first for
an already-scored (product, trend) pair needs UPDATE too.

Never caught before today: every prior environment either had zero
products with a real trend mapping (no LLM key configured, or no seed
content matching any onboarded product's category) or only ever ran this
job once per (product, trend) pair — the pure-INSERT path. It surfaced for
real the first time a product with an existing signal row (a prior
neutral_prior/category-tier row from before its trend mapping existed) got
re-scored at the 'product' tier on a second run, live against Docker:
`asyncpg.exceptions.InsufficientPrivilegeError: permission denied for
table product_demand_signals` on the UPDATE statement.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0030_demand_signal_update_grant"
down_revision: Union[str, None] = "0029_trend_novelty_score"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FORECASTING_ROLE = "app_forecasting"


def upgrade() -> None:
    op.execute(f"GRANT UPDATE ON product_demand_signals TO {FORECASTING_ROLE}")


def downgrade() -> None:
    op.execute(f"REVOKE UPDATE ON product_demand_signals FROM {FORECASTING_ROLE}")
