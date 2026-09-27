"""Manual opportunity search (GET /opportunities/explore)."""

import uuid

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.routers.opportunities import explore


def _vec(hot: int) -> str:
    v = [0.0] * 384
    v[hot] = 1.0
    return "[" + ",".join(str(x) for x in v) + "]"


async def test_explore_finds_by_name_alias_and_signal_and_ranks_products(admin_conn, make_org, make_trend):
    org_id = await make_org()
    tag = uuid.uuid4().hex[:6]
    t_name = await make_trend(f"Zq{tag} matcha latte craze", signal_count=9)
    t_alias = await make_trend(f"Green powder drinks {tag}", signal_count=4)
    t_signal = await make_trend(f"Cafe culture {tag}", signal_count=2)
    await make_trend(f"Unrelated {tag}")
    await admin_conn.execute("INSERT INTO trend_aliases (trend_id, alias_text) VALUES ($1, $2)", t_alias, f"zq{tag} matcha")
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, trend_id) VALUES ('reddit', $1, $2, $3)",
        f"x-{tag}", f"everyone is ordering zq{tag} MATCHA now", t_signal)
    await admin_conn.execute("UPDATE trends SET centroid_embedding = $1::vector WHERE id = $2", _vec(1), t_name)

    near = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, sku, source, description_embedding) "
        "VALUES ($1, 'Ceremonial Matcha Tin', 'MT-1', 'manual', $2::vector) RETURNING id", org_id, _vec(1))
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, description_embedding) "
        "VALUES ($1, 'Yoga Mat', 'manual', $2::vector)", org_id, _vec(7))
    score_id = await admin_conn.fetchval(
        "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, "
        "scoring_rules_version, computed_at) VALUES ($1, $2, 60, 70, 81.5, 'v1', now()) RETURNING id", t_name, org_id)
    opp_id = await admin_conn.fetchval(
        "INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action) "
        "VALUES ($1, $2, $3, 'ACT_NOW') RETURNING id", score_id, org_id, t_name)
    try:
        user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            results = await explore(q=f"zq{tag} matcha", limit=12, current_user=user, db=db)

        assert [r.trend_id for r in results] == [t_name, t_alias, t_signal]  # most signals first
        top = results[0]
        assert (top.opportunity_id, top.action, top.opportunity) == (opp_id, "ACT_NOW", 81.5)
        assert top.closest_products[0].product_id == near and top.closest_products[0].similarity == 1.0
        assert top.closest_products[0].mapped is False
        assert results[1].opportunity_id is None and results[1].closest_products == []  # no centroid yet
    finally:
        await admin_conn.execute("DELETE FROM opportunities WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM trend_relevance_scores WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id = $1", f"x-{tag}")
