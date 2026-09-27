"""End-to-end proof of Sprint 12's acceptance criteria
(docs/FORECASTING_ENGINE_PLAN.md): "Given a demo product with an active
trend match, when the weekly job runs, then product_demand_signals has a
forecast_rules_version-tagged row, and the Product Detail panel shows the
score with its evidence... never a bare number." Also exercises the §2
cold-start fallback chain's other two tiers (category, neutral_prior) on
sibling products in the same run.

There's no API endpoint to create a Trend directly (trends only emerge
from the detection pipeline) — this test seeds one plus its metric/
mapping/relevance-score rows via the admin DSN, the same "direct SQL for
state nothing else can produce" pattern
scripts/onboarding_catalog_smoke_test.py already uses for cleanup.

Exercises: signup -> three products (one to be trend-mapped, one
same-category unmapped, one different/no-signal category) -> seed a
Trend + TrendMetric + TrendProductMapping + TrendRelevanceScore/
Opportunity for the first -> trigger apps/forecasting-engine's two Celery
tasks directly -> poll GET /products/{id}/demand-signal for all three.

Run inside the compose stack:

    docker compose exec api python -m scripts.demand_signal_smoke_test
"""

import asyncio
import uuid
from datetime import date

import asyncpg
import httpx
from celery import Celery

from app.config import settings

BASE_URL = "http://localhost:8000"
ORG_NAME = "Demand Signal Smoke Test Org"
CATEGORY = "fitness_wellness"  # has a representative keyword set (app/category_keywords.py)

# apps/forecasting-engine's own broker (Redis db 2 — see infra/docker-compose.yml
# and that service's app/config.py) — reachable by hostname from any
# container on the same docker network, no `docker exec` into that
# container needed. This script only ever *dispatches* a task by name;
# it never imports apps/forecasting-engine's code (a genuine cross-service
# boundary, same as every other cross-service interaction in this repo).
_FORECASTING_BROKER = "redis://redis:6379/2"
_dispatch_app = Celery("demand_signal_smoke_test", broker=_FORECASTING_BROKER, backend=_FORECASTING_BROKER)


def _trigger_forecasting_task(task_name: str) -> None:
    """Dispatches a task to apps/forecasting-engine's worker and blocks
    until it completes — the same worker/beat wiring Sprint 11 verified,
    invoked directly rather than waiting for the weekly cron so this test
    finishes in seconds, not a week."""
    result = _dispatch_app.send_task(task_name)
    result.get(timeout=30)


async def main() -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        # --- signup + three products -------------------------------------
        email = f"demand-signal-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": email})
        assert r.status_code == 200, r.text
        identity_token = r.json()["identity_token"]

        r = await client.post(
            "/auth/signup", json={"organization_name": ORG_NAME},
            headers={"Authorization": f"Bearer {identity_token}"},
        )
        assert r.status_code == 200, r.text
        session_data = r.json()
        org_id = session_data["organization_id"]
        auth_headers = {"Authorization": f"Bearer {session_data['access_token']}"}

        async def create_product(name: str, sku: str) -> str:
            resp = await client.post("/products", json={"name": name, "description": "Demo product", "sku": sku}, headers=auth_headers)
            assert resp.status_code == 201, resp.text
            return resp.json()["id"]

        mapped_product_id = await create_product("Insulated Water Bottle", "DS-BOTTLE")
        unmapped_same_category_id = await create_product("Yoga Mat", "DS-MAT")
        no_category_product_id = await create_product("Unclassified Widget", "DS-WIDGET")
        print("PASS: three demo products created")

        # products.category isn't settable via the create/update API today
        # (LLM-assigned only) — set it directly for this test, same
        # "direct SQL for state nothing else can produce" reasoning as the
        # trend seed below.
        conn = await asyncpg.connect(admin_dsn)
        try:
            await conn.execute("UPDATE products SET category = $1 WHERE id = ANY($2::uuid[])",
                                CATEGORY, [uuid.UUID(mapped_product_id), uuid.UUID(unmapped_same_category_id)])

            # --- seed a Trend + TrendMetric + TrendProductMapping + TrendRelevanceScore/Opportunity ---
            trend_id = uuid.uuid4()
            await conn.execute(
                "INSERT INTO trends (id, name, status, category, lifecycle_stage) VALUES ($1, $2, 'validated', $3, 'ACCELERATING')",
                trend_id, "Demo Running Trend", [CATEGORY],
            )
            await conn.execute(
                "INSERT INTO trend_metrics (id, trend_id, period_date, signal_volume, velocity, source_breadth) "
                "VALUES ($1, $2, $3, 50, 3.5, 2)",
                uuid.uuid4(), trend_id, date.today(),
            )
            mapping_id = uuid.uuid4()
            await conn.execute(
                "INSERT INTO trend_product_mapping (id, trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
                "VALUES ($1, $2, $3, $4, 0.85, 0.85, 0.8, 1.0)",
                mapping_id, trend_id, uuid.UUID(mapped_product_id), uuid.UUID(org_id),
            )
            score_id = uuid.uuid4()
            await conn.execute(
                "INSERT INTO trend_relevance_scores (id, trend_id, organization_id, trend_strength, client_relevance, opportunity, confidence, lifecycle_stage, scoring_rules_version) "
                "VALUES ($1, $2, $3, 65, 80, 78, 74, 'ACCELERATING', 'v3')",
                score_id, trend_id, uuid.UUID(org_id),
            )
            await conn.execute(
                "INSERT INTO opportunities (id, trend_relevance_score_id, organization_id, trend_id, action, status) "
                "VALUES ($1, $2, $3, $4, 'ACT_NOW', 'active')",
                uuid.uuid4(), score_id, uuid.UUID(org_id), trend_id,
            )
        finally:
            await conn.close()
        print("PASS: seeded a Trend + mapping + relevance score for the first product")

        # --- run the two forecasting-engine jobs, in the same order beat does ---
        _trigger_forecasting_task("app.tasks.run_category_popularity")
        _trigger_forecasting_task("app.tasks.run_demand_signal")
        print("PASS: triggered run_category_popularity then run_demand_signal (both completed)")

        # --- verify category_demand_signals picked up the seeded trend's velocity ---
        conn = await asyncpg.connect(admin_dsn)
        try:
            cat_row = await conn.fetchrow(
                "SELECT popularity_score, trend_velocity_contribution, search_volume_contribution "
                "FROM category_demand_signals WHERE category = $1 ORDER BY computed_at DESC LIMIT 1",
                CATEGORY,
            )
        finally:
            await conn.close()
        assert cat_row is not None, "FAIL: no category_demand_signals row for fitness_wellness"
        assert cat_row["trend_velocity_contribution"] is not None, f"FAIL: expected a trend-velocity contribution, got {dict(cat_row)}"
        print(f"PASS: category_demand_signals computed for '{CATEGORY}': {dict(cat_row)}")

        # --- verify the mapped product got a 'product'-level signal --------
        r = await client.get(f"/products/{mapped_product_id}/demand-signal", headers=auth_headers)
        assert r.status_code == 200, r.text
        signals = r.json()
        assert len(signals) == 1, f"FAIL: expected exactly one signal row for the mapped product, got {signals}"
        signal = signals[0]
        assert signal["signal_level"] == "product", f"FAIL: expected signal_level='product', got {signal}"
        assert signal["trend_id"] is not None and signal["trend_name"] == "Demo Running Trend", f"FAIL: trend not joined in: {signal}"
        assert signal["forecast_rules_version"] == "v1", f"FAIL: expected forecast_rules_version='v1', got {signal}"
        assert signal["opportunity_contribution"] is not None, f"FAIL: missing opportunity_contribution (evidence): {signal}"
        assert signal["lifecycle_contribution"] is not None, f"FAIL: missing lifecycle_contribution (evidence): {signal}"
        print(f"PASS: mapped product got a product-level DemandSignal with full evidence: {signal}")

        # --- migration 0036: a re-run the same day keeps ONE immutable snapshot ---
        _trigger_forecasting_task("app.tasks.run_demand_signal")
        conn = await asyncpg.connect(admin_dsn)
        try:
            snapshots = await conn.fetch(
                "SELECT demand_signal, snapshot_date FROM demand_signal_snapshots WHERE product_id = $1",
                uuid.UUID(mapped_product_id),
            )
            unmapped_snapshots = await conn.fetchval(
                "SELECT count(*) FROM demand_signal_snapshots WHERE product_id <> $1 AND organization_id = "
                "(SELECT organization_id FROM products WHERE id = $1)",
                uuid.UUID(mapped_product_id),
            )
        finally:
            await conn.close()
        assert len(snapshots) == 1, f"FAIL: expected one snapshot after two same-day runs, got {[dict(x) for x in snapshots]}"
        assert unmapped_snapshots == 0, "FAIL: category/neutral_prior fallbacks must not be snapshotted"
        print(f"PASS: product-level prediction snapshotted once (same-day re-run kept it): {dict(snapshots[0])}")

        # --- verify the unmapped-but-same-category product fell back to 'category' ---
        r = await client.get(f"/products/{unmapped_same_category_id}/demand-signal", headers=auth_headers)
        assert r.status_code == 200, r.text
        signals = r.json()
        assert len(signals) == 1 and signals[0]["signal_level"] == "category", (
            f"FAIL: expected signal_level='category' for the unmapped same-category product, got {signals}"
        )
        print(f"PASS: unmapped same-category product fell back to category-level: {signals[0]}")

        # --- verify the no-category product fell all the way to 'neutral_prior' ---
        r = await client.get(f"/products/{no_category_product_id}/demand-signal", headers=auth_headers)
        assert r.status_code == 200, r.text
        signals = r.json()
        assert len(signals) == 1 and signals[0]["signal_level"] == "neutral_prior", (
            f"FAIL: expected signal_level='neutral_prior' for the no-category product, got {signals}"
        )
        assert signals[0]["confidence"] < 40, f"FAIL: neutral_prior row should be low-confidence, got {signals[0]}"
        print(f"PASS: no-category product fell all the way back to neutral_prior, correctly low-confidence: {signals[0]}")

        # --- verify purchase_recommendation.py's Sprint 12 wiring doesn't break Sprint 11 behavior ---
        # (No inventory data seeded for these products, so no recommendation
        # rows are expected — this just proves the additional read doesn't
        # throw when a demand-signal row exists alongside an inventory-less product.)
        r = await client.get(f"/products/{mapped_product_id}/purchase-recommendation", headers=auth_headers)
        assert r.status_code == 200, r.text
        print("PASS: purchase-recommendation endpoint still responds normally alongside Sprint 12's new signal data")

        print("\nAll demand-signal (Sprint 12) smoke tests passed.")

    # --- cleanup -------------------------------------------------------
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute("DELETE FROM demand_signal_snapshots WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM product_demand_signals WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM opportunities WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM trend_relevance_scores WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM trend_product_mapping WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM trend_metrics WHERE trend_id IN (SELECT id FROM trends WHERE name = 'Demo Running Trend')")
        await conn.execute("DELETE FROM trends WHERE name = 'Demo Running Trend'")
        await conn.execute("DELETE FROM client_graph_versions WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM products WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM users WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM business_profiles WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME)
        await conn.execute("DELETE FROM organizations WHERE name = $1", ORG_NAME)
        await conn.execute("DELETE FROM category_demand_signals WHERE category = $1", CATEGORY)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
