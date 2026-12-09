"""Competitor stores may be approved automatically: source 'auto' (app/tasks/store_discovery.py).

Revision ID: 0113_store_source_auto
Revises: 0112_personal_whatsapp
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0113_store_source_auto"
down_revision: Union[str, None] = "0112_personal_whatsapp"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_scrape_targets_source", "collector_scrape_targets", type_="check")
    op.create_check_constraint("ck_scrape_targets_source", "collector_scrape_targets", "source IN ('client', 'admin', 'auto')")


def downgrade() -> None:
    op.execute("UPDATE collector_scrape_targets SET source = 'admin' WHERE source = 'auto'")
    op.drop_constraint("ck_scrape_targets_source", "collector_scrape_targets", type_="check")
    op.create_check_constraint("ck_scrape_targets_source", "collector_scrape_targets", "source IN ('client', 'admin')")
