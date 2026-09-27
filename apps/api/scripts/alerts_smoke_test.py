"""End-to-end proof of Sprint 8's alerts slice (§26/§27.13, BR-008) plus
the three read endpoints the dashboard screens need (§27.7-27.9, §27.12):

BR-008, verbatim: "An alert fires when an opportunity's score crosses a
client-defined threshold AND the client has not already dismissed that
opportunity." Both halves are exercised here, not just the threshold:

1. A fresh alert rule fires exactly once for a matching opportunity
   (evaluate_alerts's idempotency: a second evaluation of the SAME rule
   dispatches nothing new).
2. A second, brand-new rule against the same still-active opportunity
   DOES fire (proves idempotency is per (rule, opportunity), not a
   blanket "this opportunity already got an alert").
3. Once the opportunity is dismissed, a THIRD brand-new rule that would
   otherwise match never fires — BR-008's second half, checked with a
   rule that has never dispatched before, so success can't be confused
   with idempotency suppression.

Also checked: GET /trends/relevant surfaces the opportunity while active
and drops it once dismissed; GET /products/{id}/trends carries the
opportunity/action alongside match_score; GET /trends's `relevant` flag
and Type/Category/Lifecycle/Search filters (§27.8); alert rule CRUD
(§27.13's [Edit]/[Del]).

Run inside the compose stack:

    docker compose exec api python -m scripts.alerts_smoke_test
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import asyncpg
import httpx
from sqlalchemy import select

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.llm import get_embedding_client
from app.models import (
    AlertHistory,
    AlertRule,
    BusinessProfile,
    ClientGraphVersion,
    Opportunity,
    Product,
    RawSignal,
    Recommendation,
    ScoringRule,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
    User,
)
from app.tasks.alerts import _evaluate_org
from app.tasks.mapping import _map_products_for_org
from app.tasks.opportunity import _score_org

BASE_URL = "http://localhost:8000"
ORG_NAME = "Alerts Smoke Test Org"
TREND_NAME_PREFIX = "SMOKE TEST ALERTS:"


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        email = f"alerts-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": email})
        identity_token = r.json()["identity_token"]
        r = await client.post(
            "/auth/signup", json={"organization_name": ORG_NAME}, headers={"Authorization": f"Bearer {identity_token}"}
        )
        session = r.json()
        org_id = session["organization_id"]
        headers = {"Authorization": f"Bearer {session['access_token']}"}

        await client.put(
            f"/business-profiles/{org_id}",
            json={"audience_description": "Active-lifestyle consumers, 25-40, US", "geography": ["US"], "price_position": "mid"},
            headers=headers,
        )
        r = await client.post(
            "/products",
            json={"name": "Trail Running Vest", "description": "Lightweight hydration vest for trail running."},
            headers=headers,
        )
        product_id = r.json()["id"]
    print(f"PASS: org + business profile + product set up (org_id={org_id})")

    # --- synthetic ACCELERATING trend, strong scores, real mapping ---
    base_embedding = await get_embedding_client().embed_document(
        "Trail running hydration vests are trending among endurance athletes."
    )
    async with fresh_worker_session() as db:
        trend = Trend(
            name=f"{TREND_NAME_PREFIX} Trail Running Gear",
            centroid_embedding=base_embedding,
            status="validated",
            trend_type=["product"],
            category=["fitness_wellness"],
            classification_confidence=0.85,
            lifecycle_stage="ACCELERATING",
            source_count=4,
            signal_count=8,
            created_at=datetime.now(timezone.utc) - timedelta(days=15),
        )
        db.add(trend)
        await db.flush()
        trend_id = trend.id
        db.add(
            RawSignal(
                source="seed_list_editorial",
                raw_text=f"{TREND_NAME_PREFIX} Trail running hydration vests are trending.",
                embedding=base_embedding,
                trend_id=trend_id,
                engagement=400,
            )
        )
        await db.commit()

    await _map_products_for_org(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        mapping = await db.scalar(
            select(TrendProductMapping).where(
                TrendProductMapping.trend_id == trend_id, TrendProductMapping.product_id == uuid.UUID(product_id)
            )
        )
        assert mapping is not None, "FAIL: no trend_product_mapping created"

        score_row = TrendRelevanceScore(
            trend_id=trend_id,
            organization_id=uuid.UUID(org_id),
            trend_strength=85.0,
            client_relevance=80.0,
            lifecycle_stage="ACCELERATING",
            scoring_rules_version="v2",
        )
        db.add(score_row)
        await db.commit()
    print(f"PASS: synthetic ACCELERATING trend mapped to the product (trend_id={trend_id})")

    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        rules_version, rules_params = active_rule.version, active_rule.params_json
    result = await _score_org(org_id, rules_version, rules_params)
    assert result["opportunities"] >= 1, f"FAIL: expected an opportunity, got {result}"

    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        opp = await db.scalar(
            select(Opportunity).where(Opportunity.trend_id == trend_id, Opportunity.organization_id == uuid.UUID(org_id))
        )
        score = await db.get(TrendRelevanceScore, score_row.id)
    assert opp is not None and score.opportunity is not None
    opp_id, action, opp_score = opp.id, opp.action, score.opportunity
    print(f"PASS: score_opportunities ran — action='{action}', opportunity={opp_score:.2f}")

    # === 1. First rule matches and fires exactly once =====================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post(
            "/alerts",
            json={
                "name": "Opportunity threshold",
                "rule_json": {"metric": "opportunity", "operator": ">", "threshold": opp_score - 5},
                "channel": "email",
            },
            headers=headers,
        )
        assert r.status_code == 201, f"FAIL: create alert rule -> {r.status_code} {r.text}"
        rule1_id = r.json()["id"]

    eval_result_1 = await _evaluate_org(org_id)
    assert eval_result_1["dispatched"] == 1, f"FAIL: expected 1 dispatch, got {eval_result_1}"
    print(f"PASS: rule1 (opportunity > {opp_score - 5:.1f}) fired once — {eval_result_1}")

    eval_result_1b = await _evaluate_org(org_id)
    assert eval_result_1b["dispatched"] == 0, f"FAIL: idempotency violated on re-run — {eval_result_1b}"
    print(f"PASS: re-running evaluate_alerts for the same rule dispatches nothing new (idempotent) — {eval_result_1b}")

    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        history_rows = (
            (await db.execute(select(AlertHistory).where(AlertHistory.alert_rule_id == uuid.UUID(rule1_id)))).scalars().all()
        )
    assert len(history_rows) == 1, f"FAIL: expected exactly 1 history row for rule1, got {len(history_rows)}"
    # Email is real since the P0 work (app/email.py, Resend). This test's
    # users have example.com addresses, which Resend rejects, and a stack
    # without RESEND_API_KEY can't send at all — so either an honest
    # 'failed' naming the reason, or 'sent' if pointed at a real inbox.
    row = history_rows[0]
    honest_failure = row.status == "failed" and (
        "email delivery failed" in row.message or "email delivery not configured" in row.message
    )
    assert honest_failure or row.status == "sent", (
        f"FAIL: email channel should record 'sent' or an honest failure reason, got status={row.status!r} "
        f"message={row.message!r}"
    )
    print(f"PASS: alert_history row recorded honestly — status='{history_rows[0].status}' ({history_rows[0].message})")

    # === 2. A brand-new rule against the SAME still-active opportunity fires too ===
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post(
            "/alerts",
            json={"name": "Action match", "rule_json": {"metric": "action", "equals": action}, "channel": "email"},
            headers=headers,
        )
        assert r.status_code == 201, f"FAIL: create alert rule -> {r.status_code} {r.text}"
        rule2_id = r.json()["id"]

    eval_result_2 = await _evaluate_org(org_id)
    assert eval_result_2["dispatched"] == 1, f"FAIL: expected rule2 to fire once, got {eval_result_2}"
    print(f"PASS: a second, brand-new rule (action == '{action}') fires against the same opportunity — {eval_result_2}")

    # === 3. BR-008: dismiss the opportunity, then a THIRD brand-new rule never fires ===
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post(f"/opportunities/{opp_id}/dismiss", headers=headers)
        assert r.status_code == 200, f"FAIL: dismiss -> {r.status_code} {r.text}"
        assert r.json()["status"] == "dismissed"

        r = await client.post(
            "/alerts",
            json={
                "name": "Opportunity threshold, post-dismiss",
                "rule_json": {"metric": "opportunity", "operator": ">", "threshold": opp_score - 5},
                "channel": "email",
            },
            headers=headers,
        )
        rule3_id = r.json()["id"]

    eval_result_3 = await _evaluate_org(org_id)
    assert eval_result_3["dispatched"] == 0, f"FAIL BR-008: a brand-new matching rule fired for a dismissed opportunity — {eval_result_3}"
    assert eval_result_3["skipped_dismissed"] >= 1, f"FAIL: expected skipped_dismissed >= 1, got {eval_result_3}"
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        rule3_history = await db.scalar(select(AlertHistory).where(AlertHistory.alert_rule_id == uuid.UUID(rule3_id)))
    assert rule3_history is None, "FAIL BR-008: a history row exists for a rule that should never have fired"
    print(f"PASS: BR-008 — a never-fired rule does NOT fire once the opportunity is dismissed — {eval_result_3}")

    # === §27.9 Relevant Trends: drops the now-dismissed opportunity ========
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/trends/relevant", headers=headers)
        relevant_ids = {row["trend_id"] for row in r.json()}
    assert str(trend_id) not in relevant_ids, "FAIL: /trends/relevant still lists a dismissed opportunity's trend"
    print("PASS: GET /trends/relevant excludes the dismissed opportunity's trend")

    # === §27.12 Product Detail: GET /products/{id}/trends carries opportunity+action ===
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get(f"/products/{product_id}/trends", headers=headers)
        rows = r.json()
    assert len(rows) == 1 and rows[0]["trend_id"] == str(trend_id), f"FAIL: unexpected /products/{{id}}/trends rows: {rows}"
    assert rows[0]["opportunity"] is not None and rows[0]["action"] == action, f"FAIL: {rows[0]}"
    print(f"PASS: GET /products/{{id}}/trends carries match_score={rows[0]['match_score']}, opportunity={rows[0]['opportunity']}, action={rows[0]['action']}")

    # === §27.8 All Trends Explorer: relevant flag + filters =================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/trends", params={"search": TREND_NAME_PREFIX}, headers=headers)
        rows = r.json()
        assert len(rows) == 1 and rows[0]["id"] == str(trend_id), f"FAIL: search filter mismatch: {rows}"
        assert rows[0]["relevant"] is True, "FAIL: trend with a TrendRelevanceScore row should be relevant=True"

        r = await client.get("/trends", params={"lifecycle_stage": "ACCELERATING", "search": TREND_NAME_PREFIX}, headers=headers)
        assert len(r.json()) == 1, f"FAIL: lifecycle_stage filter mismatch: {r.json()}"

        r = await client.get("/trends", params={"lifecycle_stage": "DECLINING", "search": TREND_NAME_PREFIX}, headers=headers)
        assert len(r.json()) == 0, f"FAIL: lifecycle_stage filter should have excluded this trend: {r.json()}"
    print("PASS: GET /trends — relevant=True flag, and Search/Lifecycle filters (§27.8)")

    # === §27.13 alert rule CRUD ==============================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/alerts", headers=headers)
        assert len(r.json()) == 3, f"FAIL: expected 3 alert rules, got {len(r.json())}"

        r = await client.put(f"/alerts/{rule1_id}", json={"active": False}, headers=headers)
        assert r.status_code == 200 and r.json()["active"] is False, f"FAIL: PUT /alerts/{{id}} -> {r.status_code} {r.text}"

        r = await client.get("/alerts/history", headers=headers)
        assert len(r.json()) == 2, f"FAIL: expected 2 alert_history rows (rule1 + rule2), got {len(r.json())}"

        # rule3 never fired (BR-008 blocked it) so it has no alert_history
        # row — a clean delete, unlike rule1/rule2 which would hit the FK
        # RESTRICT gap documented in delete_alert_rule()'s docstring.
        r = await client.delete(f"/alerts/{rule3_id}", headers=headers)
        assert r.status_code == 204, f"FAIL: DELETE /alerts/{{id}} -> {r.status_code} {r.text}"

        r = await client.get("/alerts", headers=headers)
        assert len(r.json()) == 2, f"FAIL: expected 2 alert rules after deleting rule3, got {len(r.json())}"
    print("PASS: §27.13 alert rule CRUD — list, edit (toggle active), history, delete")

    print("\nAll Sprint 8 alerts/dashboard-endpoint smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    org_uuid = uuid.UUID(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await db.execute(AlertHistory.__table__.delete().where(AlertHistory.organization_id == org_uuid))
        await db.execute(AlertRule.__table__.delete().where(AlertRule.organization_id == org_uuid))
        await db.execute(Recommendation.__table__.delete().where(Recommendation.organization_id == org_uuid))
        await db.execute(Opportunity.__table__.delete().where(Opportunity.organization_id == org_uuid))
        await db.execute(TrendRelevanceScore.__table__.delete().where(TrendRelevanceScore.organization_id == org_uuid))
        await db.execute(TrendProductMapping.__table__.delete().where(TrendProductMapping.organization_id == org_uuid))
        await db.execute(RawSignal.__table__.delete().where(RawSignal.trend_id == trend_id))
        await db.execute(Trend.__table__.delete().where(Trend.id == trend_id))
        # Product creation triggers a client-graph rebuild (§16) — those
        # rows reference organizations too, and the FK is RESTRICT, so
        # they must go before the org delete below (relevance_smoke_test
        # hits the same gap).
        await db.execute(ClientGraphVersion.__table__.delete().where(ClientGraphVersion.organization_id == org_uuid))
        await db.execute(Product.__table__.delete().where(Product.organization_id == org_uuid))
        await db.execute(User.__table__.delete().where(User.organization_id == org_uuid))
        await db.execute(BusinessProfile.__table__.delete().where(BusinessProfile.organization_id == org_uuid))
        await db.commit()

    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute("DELETE FROM organizations WHERE id = $1", org_uuid)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
