"""upside_picks: what happened 28 days after a pick (app/tasks/upside_picks.py check_upside_picks).

Revision ID: 0072_upside_checks
Revises: 0071_tracked_creators
Create Date: 2026-10-14

checked_on        the day the pick was compared with what happened next (28+ days after its week)
bought_after      Amazon's "bought in the past month" then, from the newest snapshot within 7 days
chart_rank_after  its best Best Sellers chart place then (null when it is no longer on a chart we read)
outcome           rose | held | fell | gone | no_data (the rules are in app/upside.py outcome())
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0072_upside_checks"
down_revision: Union[str, None] = "0071_tracked_creators"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("upside_picks", sa.Column("chart_rank", sa.Integer, nullable=True))
    op.add_column("upside_picks", sa.Column("checked_on", sa.Date, nullable=True))
    op.add_column("upside_picks", sa.Column("bought_after", sa.Integer, nullable=True))
    op.add_column("upside_picks", sa.Column("chart_rank_after", sa.Integer, nullable=True))
    op.add_column("upside_picks", sa.Column("outcome", sa.String, nullable=True))
    op.create_check_constraint("ck_upside_picks_outcome", "upside_picks", "outcome IS NULL OR outcome IN ('rose', 'held', 'fell', 'gone', 'no_data')")


def downgrade() -> None:
    op.drop_constraint("ck_upside_picks_outcome", "upside_picks")
    for column in ("outcome", "chart_rank_after", "bought_after", "checked_on", "chart_rank"):
        op.drop_column("upside_picks", column)
