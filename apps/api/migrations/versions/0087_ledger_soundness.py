"""outcome ledger soundness: scored results outlive a deleted product, and each Monday recommendation keeps how old its stock
count was.

Revision ID: 0087_ledger_soundness
Revises: 0086_purchase_orders
Create Date: 2026-10-25

  product_forecasts, forecast_week_outcomes,       product_id now SET NULL on delete (it was CASCADE): deleting a product no
  purchase_recommendation_snapshots,               longer erases what we said about it and how that turned out, so a client
  purchase_recommendation_outcomes                 cannot improve the Scorecard or the accuracy record by deleting the products
                                                   it was wrong about. The rows keep no name or SKU, only numbers; rows whose
                                                   product is gone are never scored from then on (there are no sales to score
                                                   them against) and are not counted as waiting
  purchase_recommendation_snapshots                when the stock count the recommendation used was taken (migration 0085);
   (+ stock_as_of)                                 a recommendation made on a count over a week old gets no verdict in the pooled
                                                   figures (app/outcomes.py)

Everything else a product owns still goes with it (migration 0081). The referential action runs as the table owner, so the
app role's missing UPDATE on the append-only ledger does not block it.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0087_ledger_soundness"
down_revision: Union[str, None] = "0086_purchase_orders"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEDGER = ("product_forecasts", "forecast_week_outcomes", "purchase_recommendation_snapshots", "purchase_recommendation_outcomes")


def _relink(table: str, rule: str) -> None:
    name = f"{table}_product_id_fkey"
    op.drop_constraint(name, table, type_="foreignkey")
    op.create_foreign_key(name, table, "products", ["product_id"], ["id"], ondelete=rule)


def upgrade() -> None:
    for table in LEDGER:
        op.alter_column(table, "product_id", nullable=True)
        _relink(table, "SET NULL")
    op.add_column("purchase_recommendation_snapshots", sa.Column("stock_as_of", sa.TIMESTAMP(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("purchase_recommendation_snapshots", "stock_as_of")
    for table in LEDGER:
        op.execute(f"DELETE FROM {table} WHERE product_id IS NULL")
        _relink(table, "CASCADE")
        op.alter_column(table, "product_id", nullable=False)
