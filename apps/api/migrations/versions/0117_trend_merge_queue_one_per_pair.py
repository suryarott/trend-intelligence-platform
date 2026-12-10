"""trend_merge_queue: one row per trend pair. dedup_trends re-queued every borderline pair on every half-hourly run, so on 2026-12-09
production held 376,322 rows for 925 pairs in the US and 491,271 for 836 in India (one pair 2,699 times), and Admin -> Trends'
review queue returned all of them. Keep each pair's decided row (approved/rejected) or else its oldest pending one, then make the
pair unique in either order: dedup_trends now skips a pair already queued.

Revision ID: 0117_trend_merge_queue_one_per_pair
Revises: 0116_site_bestsellers_source
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0117_trend_merge_queue_one_per_pair"
down_revision: Union[str, None] = "0116_site_bestsellers_source"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
        DELETE FROM trend_merge_queue q USING (
            SELECT id, row_number() OVER (PARTITION BY least(trend_id, candidate_trend_id), greatest(trend_id, candidate_trend_id)
                                          ORDER BY status = 'pending', created_at, id) AS n
            FROM trend_merge_queue) d
        WHERE q.id = d.id AND d.n > 1""")
    op.execute("CREATE UNIQUE INDEX uq_trend_merge_queue_pair ON trend_merge_queue "
               "(least(trend_id, candidate_trend_id), greatest(trend_id, candidate_trend_id))")


def downgrade() -> None:
    op.execute("DROP INDEX uq_trend_merge_queue_pair")  # the deleted repeats are not restored: they said nothing new
