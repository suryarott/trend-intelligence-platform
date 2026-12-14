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


async def test_an_auto_merge_takes_the_absorbed_trend_off_every_clients_screen(admin_conn, make_org, make_trend):
    # On 2026-12-12 production still showed clients 18 active opportunities on trends dedup had merged away: merged trends are
    # never rescored, so those cards froze. A merge now removes the absorbed trend's mappings and expires its opportunities.
    tag = uuid.uuid4().hex[:8]
    org_id = await make_org()
    older = await make_trend(f"{tag} yoga mats", status="validated", trend_type=["product"], category=["fitness"])
    newer = await make_trend(f"{tag} yoga mat", status="validated", trend_type=["product"], category=["fitness"])
    for trend_id in (older, newer):  # cosine 1.0: above auto-merge (0.90), categories overlap, both classified
        await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", vec(1.0, 0.0), trend_id)
    product = await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Mat', 'manual', 'active') RETURNING id", org_id)
    score = await admin_conn.fetchval(
        "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, scoring_rules_version, computed_at) "
        "VALUES ($1, $2, 60, 70, 65, 'v1', now()) RETURNING id", newer, org_id)
    await admin_conn.execute(
        "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) VALUES ($1, $2, $3, 0.8, 0.8, 0, 1)",
        newer, product, org_id)
    opportunity = await admin_conn.fetchval(
        "INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action, status) VALUES ($1, $2, $3, 'TEST', 'active') RETURNING id", score, org_id, newer)

    try:
        await detection._dedup_trends()

        assert await admin_conn.fetchval("SELECT merged_into_id FROM trends WHERE id = $1", newer) == older
        assert await admin_conn.fetchval("SELECT count(*) FROM trend_product_mapping WHERE trend_id = $1", newer) == 0
        assert await admin_conn.fetchval("SELECT status FROM opportunities WHERE id = $1", opportunity) == "expired"
    finally:  # make_trend deletes `older` first, which `newer` now points at
        await admin_conn.execute("UPDATE trends SET merged_into_id = NULL WHERE id = $1", newer)
        await admin_conn.execute("DELETE FROM trend_merge_queue WHERE trend_id IN ($1, $2) OR candidate_trend_id IN ($1, $2)", older, newer)
