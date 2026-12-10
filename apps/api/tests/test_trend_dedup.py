"""dedup_trends' review queue (app/tasks/detection.py): a borderline pair is queued once, not again on every half-hourly run.
On 2026-12-09 production held 376,322 queue rows for 925 pairs in the US (491,271 for 836 in India), one pair 2,699 times."""

import uuid

from app.tasks import detection


def vec(x: float, y: float) -> str:
    return "[" + ",".join(str(v) for v in [x, y] + [0.0] * 382) + "]"


async def test_a_borderline_pair_is_queued_once_and_a_decided_one_never_again(admin_conn, make_trend):
    # cosine 0.8: above the review bar (0.75), below auto-merge (0.90). Unclassified pairs queue too, so give both a type.
    tag = uuid.uuid4().hex[:8]
    a = await make_trend(f"{tag} cold brew", status="validated", trend_type=["product"], category=["food"])
    b = await make_trend(f"{tag} iced coffee", status="validated", trend_type=["product"], category=["food"])
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", vec(1.0, 0.0), a)
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", vec(0.8, 0.6), b)
    pair = "SELECT status FROM trend_merge_queue WHERE (trend_id, candidate_trend_id) IN (($1, $2), ($2, $1))"
    try:
        await detection._dedup_trends()
        await detection._dedup_trends()
        assert [r["status"] for r in await admin_conn.fetch(pair, a, b)] == ["pending"]

        await admin_conn.execute("UPDATE trend_merge_queue SET status = 'rejected' WHERE trend_id IN ($1, $2)", a, b)  # Keep separate
        await detection._dedup_trends()
        assert [r["status"] for r in await admin_conn.fetch(pair, a, b)] == ["rejected"]
    finally:
        await admin_conn.execute("DELETE FROM trend_merge_queue WHERE trend_id IN ($1, $2) OR candidate_trend_id IN ($1, $2)", a, b)
