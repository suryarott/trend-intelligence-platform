"""End-to-end proof of Sprint 7's exit criteria (§20-23, BR-004/006/007):
"Confidence < 40 never yields ACT NOW/MARKET/TEST — only MONITOR or
IGNORE; every displayed opportunity carries evidence links, affected
products, lifecycle, confidence, and at least one risk statement."

Two parts:

1. _decide_action() checked directly against §24's worked example
   (client "MoveWell") with its exact numbers — the spec provides two
   fully worked cases with known-correct outputs, including one the
   document itself calls out as a *correction* (Pilates: a naive
   "PEAK always -> MARKET" reading is wrong once Opportunity drops below
   55). Testing the decision function directly against these exact
   numbers is strictly more precise than deriving them through the full
   stack's own TrendStrength/ClientRelevance computation, which has its
   own normalization assumptions layered on top (already covered by
   scripts/relevance_smoke_test.py).

2. The real pipeline end-to-end: a synthetic trend/mapping/relevance-score
   setup, run through score_opportunities_task's underlying function,
   checked against BR-004 (confidence gate), BR-006 (mapping-gated
   opportunity creation), and the mandatory explanation shape.

Run inside the compose stack:

    docker compose exec api python -m scripts.opportunity_smoke_test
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
    BusinessProfile,
    ClientGraphVersion,
    Opportunity,
    Organization,
    Product,
    RawSignal,
    Recommendation,
    ScoringRule,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
    User,
)
from app.tasks.mapping import _map_products_for_org
from app.tasks.opportunity import _decide_action, _score_org

BASE_URL = "http://localhost:8000"
ORG_NAME = "Opportunity Smoke Test Org"
TREND_NAME_PREFIX = "SMOKE TEST OPPORTUNITY:"

# §24's exact decision-table thresholds (also what migration 0011 seeded
# into scoring_rules v2 — re-declared here so this half of the test
# doesn't depend on the DB already having the right version, only on the
# numbers actually matching §22's pseudocode).
THRESHOLDS = {
    "confidence_gate": 40,
    "opportunity_act_now": 75,
    "opportunity_test_or_market": 55,
    "opportunity_monitor_floor": 30,
    "declining_relevance_recurrence_watch": 80,
}


def main_part1() -> None:
    # --- Run Club Culture: Opportunity=81.16, Confidence=74.25, ACCELERATING -> ACT_NOW
    action = _decide_action(
        opportunity=81.16, confidence=74.25, lifecycle_stage="ACCELERATING", client_relevance=83.8,
        thresholds=THRESHOLDS,
    )
    assert action == "ACT_NOW", f"FAIL: Run Club Culture should be ACT_NOW, got {action}"
    print("PASS: §24's Run Club Culture example (Opportunity=81.16, Confidence=74.25, ACCELERATING) -> ACT_NOW")

    # --- Pilates: Opportunity=38.2, Confidence=66.0, PEAK -> MONITOR (the
    # spec's own *corrected* answer — a naive "PEAK -> MARKET" is wrong here).
    action = _decide_action(
        opportunity=38.2, confidence=66.0, lifecycle_stage="PEAK", client_relevance=79.5, thresholds=THRESHOLDS,
    )
    assert action == "MONITOR", f"FAIL: Pilates should be MONITOR (the spec's corrected answer), got {action}"
    print("PASS: §24's Pilates example (Opportunity=38.2, Confidence=66.0, PEAK) -> MONITOR, not the naive MARKET")

    # --- BR-004: confidence < 40 caps action at MONITOR regardless of Opportunity.
    action = _decide_action(
        opportunity=95.0, confidence=39.9, lifecycle_stage="ACCELERATING", client_relevance=90.0,
        thresholds=THRESHOLDS,
    )
    assert action == "MONITOR", f"FAIL: BR-004's confidence gate should cap this at MONITOR, got {action}"
    print("PASS: BR-004 — confidence=39.9 caps a would-be ACT_NOW (opportunity=95) down to MONITOR")

    # --- Below every threshold, no lifecycle exception -> IGNORE.
    action = _decide_action(
        opportunity=10.0, confidence=50.0, lifecycle_stage="ACCELERATING", client_relevance=20.0,
        thresholds=THRESHOLDS,
    )
    assert action == "IGNORE", f"FAIL: expected IGNORE, got {action}"
    print("PASS: low opportunity, non-declining lifecycle, low relevance -> IGNORE")

    # --- DECLINING + high relevance -> MONITOR for possible recurrence,
    # not IGNORE outright.
    action = _decide_action(
        opportunity=10.0, confidence=50.0, lifecycle_stage="DECLINING", client_relevance=85.0,
        thresholds=THRESHOLDS,
    )
    assert action == "MONITOR", f"FAIL: DECLINING + relevance>=80 should MONITOR for recurrence, got {action}"
    print("PASS: DECLINING lifecycle + relevance=85 (>=80) -> MONITOR for possible recurrence, not IGNORE")


async def main_part2() -> None:
    # === Setup: org, business profile, product ================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        email = f"opportunity-{uuid.uuid4()}@example.com"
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
            json={
                "audience_description": "Active-lifestyle consumers, 25-40, US",
                "geography": ["US"],
                "price_position": "mid",
            },
            headers=headers,
        )
        r = await client.post(
            "/products",
            json={
                "name": "Recovery Slide Sandal",
                "description": "Cushioned recovery slide sandal for post-workout comfort, EVA foam sole.",
            },
            headers=headers,
        )
        product_id = r.json()["id"]
    print(f"PASS: org + business profile + product set up (org_id={org_id})")

    # --- synthetic ACCELERATING trend with strong scores + a real mapping ---
    base_embedding = await get_embedding_client().embed_document(
        "Recovery slide sandals with cushioned soles for post-workout comfort are trending."
    )
    async with fresh_worker_session() as db:
        trend = Trend(
            name=f"{TREND_NAME_PREFIX} Recovery Sandals",
            centroid_embedding=base_embedding,
            status="validated",
            trend_type=["product"],
            category=["fitness_wellness"],
            classification_confidence=0.85,
            lifecycle_stage="ACCELERATING",
            source_count=4,
            signal_count=8,
            created_at=datetime.now(timezone.utc) - timedelta(days=20),
        )
        db.add(trend)
        await db.flush()
        trend_id = trend.id
        db.add(
            RawSignal(
                source="seed_list_editorial",
                raw_text=f"{TREND_NAME_PREFIX} Recovery slide sandals are trending among athletes.",
                embedding=base_embedding,
                trend_id=trend_id,
                engagement=500,
            )
        )
        await db.commit()

    mapping_result = await _map_products_for_org(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        mapping = await db.scalar(
            select(TrendProductMapping).where(
                TrendProductMapping.trend_id == trend_id, TrendProductMapping.product_id == uuid.UUID(product_id)
            )
        )
        assert mapping is not None, f"FAIL: no trend_product_mapping created — {mapping_result}"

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

    # === Run score_opportunities for this org ===================================
    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        assert active_rule is not None, "FAIL: no active scoring_rules version"
        rules_version, rules_params = active_rule.version, active_rule.params_json

    result = await _score_org(org_id, rules_version, rules_params)
    assert result["opportunities"] >= 1, f"FAIL: expected >=1 opportunity written, got {result}"
    assert result["recommendations"] >= 1, f"FAIL: expected >=1 recommendation written, got {result}"
    print(f"PASS: score_opportunities ran — {result}")

    # === BR-006: mapping-gated opportunity creation =============================
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        opp = await db.scalar(
            select(Opportunity).where(Opportunity.trend_id == trend_id, Opportunity.organization_id == uuid.UUID(org_id))
        )
        assert opp is not None, "FAIL: no Opportunity row created for a mapped (trend, org) pair — violates BR-006"
        assert opp.action in ("ACT_NOW", "MARKET", "TEST", "MONITOR", "IGNORE"), f"FAIL: unexpected action {opp.action}"
    print(f"PASS: BR-006 — Opportunity row created for the mapped pair, action='{opp.action}'")

    # === BR-004: confidence gate, checked against this trend's ACTUAL computed confidence ===
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        refreshed_score = await db.get(TrendRelevanceScore, score_row.id)
        assert refreshed_score.opportunity is not None and refreshed_score.confidence is not None, (
            "FAIL: trend_relevance_scores row wasn't updated with opportunity/confidence"
        )
        if refreshed_score.confidence < 40:
            assert opp.action in ("MONITOR", "IGNORE"), (
                f"FAIL: confidence={refreshed_score.confidence} < 40 but action={opp.action} — violates BR-004"
            )
        print(
            f"PASS: BR-004 respected — confidence={refreshed_score.confidence:.2f}, "
            f"opportunity={refreshed_score.opportunity:.2f}, action='{opp.action}'"
        )

    # === Mandatory explanation shape (§22) =======================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get(f"/opportunities/{opp.id}", headers=headers)
        detail = r.json()
    assert detail["explanation"] is not None, "FAIL: no explanation attached to the opportunity"
    explanation = detail["explanation"]
    for field in ("why_matched", "evidence_links", "affected_products", "lifecycle", "confidence", "risks", "suggested_next_step"):
        assert field in explanation, f"FAIL: explanation missing required field '{field}': {explanation}"
    assert len(explanation["evidence_links"]) >= 1, "FAIL: explanation has no evidence links"
    assert len(explanation["affected_products"]) >= 1, "FAIL: explanation has no affected products"
    assert len(explanation["risks"]) >= 1, "FAIL: explanation has no risk statements"
    print(
        f"PASS: every displayed opportunity carries evidence_links ({len(explanation['evidence_links'])}), "
        f"affected_products ({len(explanation['affected_products'])}), lifecycle, confidence, and "
        f"risks ({len(explanation['risks'])}) — §22's mandatory shape"
    )

    print("\nAll Sprint 7 opportunity/recommendation smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    org_uuid = uuid.UUID(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await db.execute(Recommendation.__table__.delete().where(Recommendation.organization_id == org_uuid))
        await db.execute(Opportunity.__table__.delete().where(Opportunity.organization_id == org_uuid))
        await db.execute(TrendRelevanceScore.__table__.delete().where(TrendRelevanceScore.organization_id == org_uuid))
        await db.execute(TrendProductMapping.__table__.delete().where(TrendProductMapping.organization_id == org_uuid))
        # Sprint 5-6 added client_graph_versions (FK to organizations) after
        # this cleanup section was written — deleting the org without this
        # first trips a FK violation now that build_client_graph runs as
        # part of onboarding/product-edit, not just on-demand.
        await db.execute(ClientGraphVersion.__table__.delete().where(ClientGraphVersion.organization_id == org_uuid))
        await db.execute(RawSignal.__table__.delete().where(RawSignal.trend_id == trend_id))
        await db.execute(Trend.__table__.delete().where(Trend.id == trend_id))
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


async def main() -> None:
    main_part1()
    await main_part2()


if __name__ == "__main__":
    asyncio.run(main())
