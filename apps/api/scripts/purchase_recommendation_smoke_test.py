"""End-to-end proof of Addendum §42 (Inventory-Aware Purchase
Recommendations): the formula, BR-019/020/021, and the API/DB layers
around them.

Checks, against §42.3's worked example (client "MoveWell", Run Club
Culture x Insulated Water Bottle — current_stock=420,
avg_weekly_sell_through=85, lead_time=21 days, safety_stock_days=10,
moq=200, opportunity=81, lifecycle=ACCELERATING, match_score=0.865):

  demand_uplift_multiplier = max(1.0, 1 + (1.6*1.15 - 1) * 0.865) = 1.727
  projected_demand = round(85 * 1.727 * 8)  = 1174
  safety_stock      = round(10/7 * 85)       = 121
  raw_qty            = 1174 + 121 - 420       = 875
  recommended_qty    = ceil(875/200)*200      = 1000   (BR-020)
  adjusted_coverage  = 420 / (85*1.727)       = 2.86 weeks < lead_time (3wk) -> CRITICAL (BR-021)

Also checks the "no active mapping" routine-recommendation branch
(§42.5/§42.6: trend_id NULL, trend_driven False, no urgency framing).

Run inside the compose stack:

    docker compose exec api python -m scripts.purchase_recommendation_smoke_test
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
    Organization,
    Product,
    ProductInventory,
    PurchaseRecommendation,
    RawSignal,
    ScoringRule,
    Trend,
    TrendProductMapping,
    TrendRelevanceScore,
    User,
)
from app.tasks.purchase_recommendation import _compute_org

BASE_URL = "http://localhost:8000"
ORG_NAME = "Purchase Recommendation Smoke Test Org"
TREND_NAME_PREFIX = "SMOKE TEST PURCHASE REC:"


async def main() -> None:
    # === Setup: org, product, inventory ==========================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        email = f"purchase-rec-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": email})
        identity_token = r.json()["identity_token"]
        r = await client.post(
            "/auth/signup", json={"organization_name": ORG_NAME}, headers={"Authorization": f"Bearer {identity_token}"}
        )
        session = r.json()
        org_id = session["organization_id"]
        headers = {"Authorization": f"Bearer {session['access_token']}"}

        r = await client.post(
            "/products",
            json={
                "name": "Insulated Water Bottle",
                "description": "Insulated steel water bottle for active/outdoor use.",
            },
            headers=headers,
        )
        bottle_id = r.json()["id"]

        r = await client.post(
            "/products", json={"name": "Gym Bag Routine", "description": "Gym duffel bag."}, headers=headers
        )
        bag_id = r.json()["id"]

        # §42.3's exact worked-example inventory numbers.
        r = await client.patch(
            f"/products/{bottle_id}/inventory",
            json={
                "current_stock": 420,
                "avg_weekly_sell_through": 85,
                "lead_time_days": 21,
                "safety_stock_days": 10,
                "moq": 200,
            },
            headers=headers,
        )
        assert r.status_code == 200, f"FAIL: inventory PATCH failed: {r.text}"
        assert r.json()["current_stock"] == 420, f"FAIL: inventory not persisted: {r.json()}"

        # Gym Bag gets inventory but no trend mapping at all -> routine branch.
        r = await client.patch(
            f"/products/{bag_id}/inventory",
            json={"current_stock": 95, "avg_weekly_sell_through": 18, "lead_time_days": 35, "safety_stock_days": 14, "moq": 50},
            headers=headers,
        )
        assert r.status_code == 200, f"FAIL: routine-branch inventory PATCH failed: {r.text}"
    print(f"PASS: org + two products + inventory data set up (org_id={org_id})")

    # --- synthetic ACCELERATING trend, mapped to the bottle at exactly §24's
    # Run Club Culture x Insulated Water Bottle match components -------------
    base_embedding = await get_embedding_client().embed_document(
        f"{TREND_NAME_PREFIX} Run club culture — group running is trending among active-lifestyle consumers."
    )
    async with fresh_worker_session() as db:
        trend = Trend(
            name=f"{TREND_NAME_PREFIX} Run Club Culture",
            centroid_embedding=base_embedding,
            status="validated",
            trend_type=["social"],
            category=["fitness_wellness"],
            classification_confidence=0.85,
            lifecycle_stage="ACCELERATING",
            source_count=4,
            signal_count=8,
            created_at=datetime.now(timezone.utc) - timedelta(days=45),
        )
        db.add(trend)
        await db.flush()
        trend_id = trend.id
        db.add(
            RawSignal(
                source="seed_list_editorial",
                raw_text=f"{TREND_NAME_PREFIX} Run club culture is accelerating.",
                embedding=base_embedding,
                trend_id=trend_id,
                engagement=500,
            )
        )
        await db.commit()

    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        # §24's own worked components (0.5*0.85 + 0.3*0.8 + 0.2*1.0 = 0.865).
        db.add(
            TrendProductMapping(
                trend_id=trend_id,
                product_id=uuid.UUID(bottle_id),
                organization_id=uuid.UUID(org_id),
                match_score=0.865,
                semantic_sim=0.85,
                attribute_overlap=0.8,
                category_match=1.0,
            )
        )
        db.add(
            TrendRelevanceScore(
                trend_id=trend_id,
                organization_id=uuid.UUID(org_id),
                trend_strength=60.25,
                client_relevance=83.8,
                opportunity=81.0,  # §24's worked Opportunity score -> band_uplift's ">=80" band
                confidence=74.25,
                lifecycle_stage="ACCELERATING",
                scoring_rules_version="v3",
            )
        )
        await db.commit()
    print(f"PASS: synthetic ACCELERATING trend mapped to Insulated Water Bottle (trend_id={trend_id})")

    # === Run compute_purchase_recommendations for this org =======================
    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        assert active_rule is not None, "FAIL: no active scoring_rules version"
        assert "purchase_recommendation" in active_rule.params_json, (
            "FAIL: active scoring_rules version has no purchase_recommendation section — migration 0023 didn't apply"
        )
        rules_version, rules_params = active_rule.version, active_rule.params_json

    result = await _compute_org(org_id, rules_version, rules_params)
    assert result["trend_driven_recommendations"] >= 1, f"FAIL: expected >=1 trend-driven row, got {result}"
    assert result["routine_recommendations"] >= 1, f"FAIL: expected >=1 routine row, got {result}"
    print(f"PASS: compute_purchase_recommendations ran — {result}")

    # === §42.3's exact worked numbers =============================================
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        rec = await db.scalar(
            select(PurchaseRecommendation).where(
                PurchaseRecommendation.product_id == uuid.UUID(bottle_id), PurchaseRecommendation.trend_id == trend_id
            )
        )
        assert rec is not None, "FAIL: no trend-driven purchase_recommendations row for the bottle"
        assert abs(float(rec.demand_uplift_multiplier) - 1.727) < 0.01, (
            f"FAIL: demand_uplift_multiplier should be ~1.727, got {rec.demand_uplift_multiplier}"
        )
        assert rec.recommended_qty == 1000, f"FAIL: recommended_qty should be 1000 (BR-020 MOQ-rounded), got {rec.recommended_qty}"
        assert rec.risk_level == "CRITICAL", f"FAIL: risk_level should be CRITICAL, got {rec.risk_level}"
        assert rec.trend_driven is True, "FAIL: trend_driven should be True (multiplier 1.727 >= threshold 1.05) — BR-019"
        print(
            f"PASS: §42.3 worked example reproduced exactly — multiplier={float(rec.demand_uplift_multiplier):.3f}, "
            f"recommended_qty={rec.recommended_qty}, risk_level={rec.risk_level}"
        )

        routine = await db.scalar(
            select(PurchaseRecommendation).where(
                PurchaseRecommendation.product_id == uuid.UUID(bag_id), PurchaseRecommendation.trend_id.is_(None)
            )
        )
        assert routine is not None, "FAIL: no routine purchase_recommendations row for the unmapped Gym Bag"
        assert routine.trend_driven is False, "FAIL: routine row should have trend_driven=False (BR-019)"
        print(f"PASS: §42.5/§42.6 routine branch — no-mapping product got a trend_id=NULL, trend_driven=False row")

    # === API layer =================================================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get(f"/products/{bottle_id}/purchase-recommendation", headers=headers)
        rows = r.json()
        assert len(rows) >= 1, f"FAIL: GET purchase-recommendation returned no rows: {rows}"
        assert rows[0]["recommended_qty"] == 1000, f"FAIL: API row mismatch: {rows[0]}"
        assert rows[0]["trend_name"] == f"{TREND_NAME_PREFIX} Run Club Culture", f"FAIL: trend_name not joined in: {rows[0]}"
    print("PASS: GET /products/{id}/purchase-recommendation returns the trend-driven row with trend_name joined")

    print("\nAll Addendum §42 purchase-recommendation smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    org_uuid = uuid.UUID(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await db.execute(PurchaseRecommendation.__table__.delete().where(PurchaseRecommendation.organization_id == org_uuid))
        await db.execute(ProductInventory.__table__.delete().where(ProductInventory.organization_id == org_uuid))
        await db.execute(TrendRelevanceScore.__table__.delete().where(TrendRelevanceScore.organization_id == org_uuid))
        await db.execute(TrendProductMapping.__table__.delete().where(TrendProductMapping.organization_id == org_uuid))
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


if __name__ == "__main__":
    asyncio.run(main())
