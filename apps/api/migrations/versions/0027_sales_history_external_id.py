"""sales_history.external_id — dedup for the Shopify orders sync.

Revision ID: 0027_sales_history_external_id
Revises: 0026_forecasting_org_grant
Create Date: 2026-09-18

Sprint 13's Shopify connector re-fetches an overlapping window on every
sync (the incremental cursor is `max(sale_date) WHERE source='shopify'`,
a date, not a precise watermark — same day can legitimately be re-synced)
so a line item fetched twice must not become two sales_history rows.
Same dedup idiom as staged_raw_signals/staged_products (migration 0017):
a nullable `external_id`, unique together with `source` only where it's
actually set — the CSV-upload path never populates it and stays
unaffected.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027_sales_history_external_id"
down_revision: Union[str, None] = "0026_forecasting_org_grant"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sales_history", sa.Column("external_id", sa.String, nullable=True))
    op.create_index(
        "ix_sales_history_source_external_id",
        "sales_history",
        ["source", "external_id"],
        unique=True,
        postgresql_where=sa.text("external_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_sales_history_source_external_id", table_name="sales_history")
    op.drop_column("sales_history", "external_id")
