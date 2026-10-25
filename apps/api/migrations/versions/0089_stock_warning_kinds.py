"""demand events: two more kinds, running out (stockout_risk) and too much stock (overstock_risk).

Revision ID: 0089_stock_warning_kinds
Revises: 0088_inventory_unit_cost
Create Date: 2026-10-25

The early warnings only ever said demand was up (app/demand_sensing.py). The table's check constraint (migration 0057) allowed
only those three kinds.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0089_stock_warning_kinds"
down_revision: Union[str, None] = "0088_inventory_unit_cost"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "kind IN ('sales_surge', 'search_surge', 'trend_surge')"
NEW = "kind IN ('sales_surge', 'search_surge', 'trend_surge', 'stockout_risk', 'overstock_risk')"


def upgrade() -> None:
    op.drop_constraint("ck_demand_events_kind", "demand_events", type_="check")
    op.create_check_constraint("ck_demand_events_kind", "demand_events", NEW)


def downgrade() -> None:
    op.execute("DELETE FROM demand_events WHERE kind IN ('stockout_risk', 'overstock_risk')")
    op.drop_constraint("ck_demand_events_kind", "demand_events", type_="check")
    op.create_check_constraint("ck_demand_events_kind", "demand_events", OLD)
