"""Pilot metrics (Precision@10, adoption) computed through the real
app_admin role — also proves migration 0038's grants are sufficient."""

import uuid

from app.routers.admin_pilot_metrics import compute_pilot_metrics


async def test_precision_at_10_and_adoption(admin_conn, admin_db, make_org, make_trend):
    org_id = await make_org()
    trend_id = await make_trend()
    role_id = await admin_conn.fetchval("SELECT id FROM roles LIMIT 1")
    user_id = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, $2, $3) RETURNING id",
        org_id, role_id, f"{uuid.uuid4().hex[:8]}@test.invalid",
    )
    opp_ids = []
    try:
        # 12 surfaced opportunities scored 100, 99, ... 89, plus one IGNORE.
        for i, action in enumerate(["ACT_NOW"] * 12 + ["IGNORE"]):
            score_id = await admin_conn.fetchval(
                "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, "
                "opportunity, scoring_rules_version, computed_at) VALUES ($1, $2, 50, 50, $3, 'v1', now()) RETURNING id",
                trend_id, org_id, 100.0 - i,
            )
            opp_ids.append(await admin_conn.fetchval(
                "INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action) "
                "VALUES ($1, $2, $3, $4) RETURNING id", score_id, org_id, trend_id, action))

        async def rate(idx, rating):
            await admin_conn.execute(
                "INSERT INTO opportunity_feedback (opportunity_id, organization_id, rating, submitted_by) "
                "VALUES ($1, $2, $3, $4)", opp_ids[idx], org_id, rating, user_id)

        # Top 10 = indexes 0-9. Rate 5 of them: 4 accurate, 1 inaccurate.
        for idx in (0, 1, 2, 3):
            await rate(idx, "accurate")
        await rate(4, "inaccurate")
        await rate(11, "inaccurate")  # outside the top 10 — must not count
        # Acted on 3 of 12 surfaced; one rated item was dismissed.
        for idx in (0, 5, 11):
            await admin_conn.execute("UPDATE opportunities SET status = 'acted' WHERE id = $1", opp_ids[idx])
        await admin_conn.execute("UPDATE opportunities SET status = 'dismissed' WHERE id = $1", opp_ids[4])

        report = await compute_pilot_metrics(admin_db, window_days=14)
        row = next(r for r in report.organizations if r.organization_id == org_id)

        assert row.surfaced == 12 and row.acted == 3
        assert row.adoption_rate == 0.25 and row.meets_adoption_target is True
        # The dismissed-but-rated item still counts as a miss.
        assert row.top10_rated == 5 and row.top10_accurate == 4
        assert row.precision_at_10 == 0.8 and row.meets_precision_target is True
    finally:
        await admin_conn.execute("DELETE FROM opportunity_feedback WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM opportunities WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM trend_relevance_scores WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM users WHERE id = $1", user_id)


async def test_no_data_reports_none_not_zero(admin_db, make_org):
    org_id = await make_org()
    report = await compute_pilot_metrics(admin_db, window_days=14)
    row = next(r for r in report.organizations if r.organization_id == org_id)
    assert row.adoption_rate is None and row.precision_at_10 is None
    assert row.meets_precision_target is None and row.meets_adoption_target is None
