"""Let a client delete a product (owner, 2026-10-16: delete one product or the whole catalogue).

Revision ID: 0081_product_delete_cascade
Revises: 0080_keyword_dynamics
Create Date: 2026-10-16

Eight tables pointed at products with NO ACTION, so deleting any product that had a trend match, inventory, a recommendation, a demand
signal, a forecast outcome, a snapshot, an enrichment or sales failed. Now a product's own derived data goes with it (CASCADE), and the
client's uploaded sales rows are kept with the link cleared (SET NULL: they are the client's records, and the SKU stays on each row).
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0081_product_delete_cascade"
down_revision: Union[str, None] = "0080_keyword_dynamics"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RULES = {
    "trend_product_mapping": "CASCADE",
    "product_inventory": "CASCADE",
    "purchase_recommendations": "CASCADE",
    "product_demand_signals": "CASCADE",
    "forecast_outcomes": "CASCADE",
    "demand_signal_snapshots": "CASCADE",
    "product_enrichments": "CASCADE",
    "sales_history": "SET NULL",
}


def _relink(table: str, rule: str | None) -> None:
    name = f"{table}_product_id_fkey"
    op.drop_constraint(name, table, type_="foreignkey")
    op.create_foreign_key(name, table, "products", ["product_id"], ["id"], ondelete=rule)


def upgrade() -> None:
    for table, rule in RULES.items():
        _relink(table, rule)


def downgrade() -> None:
    for table in RULES:
        _relink(table, None)
