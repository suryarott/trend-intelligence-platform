"""End-to-end proof of Sprint 5-6's exit criteria:

"Negative 7-day velocity flips a trend to DECLINING within one job run;
a mapped product/trend pair >=0.45 appears on both Trend Detail and
Product Detail; fixed inputs reproduce identical scores, tagged with the
scoring_rules_version used."

Uses a synthetic trend with hand-constructed trend_metrics history, same
reasoning as Sprint 3-4's dedup test: organically producing 14+ days of
real signal-volume history through the seed-list pipeline isn't practical
in a single test run, and precise control over the velocity numbers is
exactly what's being tested here, not the ingestion pipeline itself
(already covered by scripts/ingestion_detection_smoke_test.py).

Run inside the compose stack:

    docker compose exec api python -m scripts.relevance_smoke_test
"""

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone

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
    RawSignal,
    ScoringRule,
    Trend,
    TrendLifecycleEvent,
    TrendMetric,
    TrendProductMapping,
    TrendRelevanceScore,
    User,
)
from app.tasks.client_graph import _build_client_graph
from app.tasks.lifecycle import _compute_lifecycle
from app.tasks.mapping import _map_products_for_org
from app.tasks.relevance import _score_org

BASE_URL = "http://localhost:8000"
ORG_NAME = "Relevance Smoke Test Org"
TREND_NAME_PREFIX = "SMOKE TEST RELEVANCE:"


async def main() -> None:
    # === Setup: org, business profile, product, synthetic trend ============

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        email = f"relevance-{uuid.uuid4()}@example.com"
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
                "brand_constraints": ["no synthetic leather"],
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
        product = r.json()
        product_id = product["id"]
    print(f"PASS: org + business profile + product set up (org_id={org_id})")

    # --- synthetic trend + declining history + one matching signal ----------
    base_embedding = await get_embedding_client().embed_document(
        "Recovery slide sandals with cushioned soles for post-workout comfort are trending."
    )
    today = date.today()
    async with fresh_worker_session() as db:
        trend = Trend(
            name=f"{TREND_NAME_PREFIX} Recovery Sandals",
            centroid_embedding=base_embedding,
            status="unvalidated",
            trend_type=["product"],
            category=["fitness_wellness"],
            source_count=2,
            signal_count=8,
            created_at=datetime.now(timezone.utc) - timedelta(days=30),  # well past the 14-day EMERGING window
        )
        db.add(trend)
        await db.flush()
        trend_id = trend.id

        # Declining series: t-14 -> t-7 -> t all drop, so velocity_7d < 0.
        # Only t-7 and t-14 are pre-seeded directly as trend_metrics rows —
        # compute_lifecycle's own _snapshot_today() recomputes TODAY's row
        # from a fresh count of raw_signals actually ingested today, so
        # pre-seeding a today-row here would just get silently overwritten
        # (hit for real: it clobbered a hand-set volume=2 down to 1, since
        # only one RawSignal existed for today). Two RawSignal rows dated
        # today gives volume(t)=2 for real, matching the series' intent.
        for days_ago, volume in [(14, 15), (7, 10)]:
            db.add(
                TrendMetric(
                    trend_id=trend_id,
                    period_date=today - timedelta(days=days_ago),
                    signal_volume=volume,
                    source_breadth=2,
                )
            )

        for i in range(2):
            db.add(
                RawSignal(
                    source="seed_list_editorial",
                    raw_text=f"{TREND_NAME_PREFIX} Recovery slide sandals are declining in search interest #{i}.",
                    embedding=base_embedding,
                    trend_id=trend_id,
                    engagement=100,
                )
            )
        await db.commit()
    print(f"PASS: synthetic trend seeded with a declining trend_metrics history (trend_id={trend_id})")

    # === Part 1: compute_lifecycle -> DECLINING within one run ==============

    lifecycle_result = await _compute_lifecycle()
    async with fresh_worker_session() as db:
        refreshed = await db.get(Trend, trend_id)
        assert refreshed.lifecycle_stage == "DECLINING", (
            f"FAIL: expected DECLINING after one compute_lifecycle run, got {refreshed.lifecycle_stage} "
            f"(job result: {lifecycle_result})"
        )
        event = await db.scalar(
            select(TrendLifecycleEvent)
            .where(TrendLifecycleEvent.trend_id == trend_id, TrendLifecycleEvent.stage == "DECLINING")
        )
        assert event is not None, "FAIL: no trend_lifecycle_events row recorded for the DECLINING transition"
    print(f"PASS: negative 7-day velocity flipped the trend to DECLINING within one job run — {lifecycle_result}")

    # === Part 2: build_client_graph ==========================================

    graph_result = await _build_client_graph(org_id)
    version_before_patch = graph_result["version"]
    assert graph_result["product_count"] == 1, f"FAIL: expected 1 product in the graph, got {graph_result}"
    print(f"PASS: build_client_graph produced version {version_before_patch} with the org's product — {graph_result}")

    # Edit the product -> should trigger a rebuild (event-driven, via the
    # products router's _trigger_client_graph_rebuild) and bump the version.
    # Polled, not a fixed sleep: setup (the business-profile PUT and the
    # product POST above) already queued two rebuilds of its own that may
    # still be in flight, and each Celery prefork worker cold-loads the
    # embedding model on first use (~7s) — a short fixed sleep here raced
    # that and failed once already.
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        await client.patch(f"/products/{product_id}", json={"category": "fitness_wellness"}, headers=headers)

    latest = None
    for _ in range(40):
        await asyncio.sleep(1)
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            latest = await db.scalar(
                select(ClientGraphVersion)
                .where(ClientGraphVersion.organization_id == uuid.UUID(org_id), ClientGraphVersion.is_current.is_(True))
            )
        if latest is not None and latest.version > version_before_patch:
            break
    assert latest is not None and latest.version > version_before_patch, (
        f"FAIL: expected an event-driven rebuild after PATCH /products/{{id}} to bump the version past "
        f"{version_before_patch}, got version={latest.version if latest else None}"
    )
    print(f"PASS: editing a product triggered an event-driven graph rebuild (now version {latest.version})")

    # === Part 3: map_products_to_trends -> BR-005's >=0.45 threshold ========

    mapping_result = await _map_products_for_org(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        mapping = await db.scalar(
            select(TrendProductMapping).where(
                TrendProductMapping.trend_id == trend_id, TrendProductMapping.product_id == uuid.UUID(product_id)
            )
        )
        assert mapping is not None, f"FAIL: no trend_product_mapping row created — {mapping_result}"
        assert mapping.match_score >= settings.trend_product_mapping_threshold, (
            f"FAIL: match_score {mapping.match_score} is below BR-005's {settings.trend_product_mapping_threshold}"
        )
    print(
        f"PASS: product/trend pair mapped at match_score={mapping.match_score:.3f} "
        f"(>= BR-005's {settings.trend_product_mapping_threshold}) — {mapping_result}"
    )

    # --- exit criteria's literal wording: visible on BOTH detail views ------
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get(f"/trends/{trend_id}", headers=headers)
        trend_detail = r.json()
        r = await client.get(f"/products/{product_id}/trend-mappings", headers=headers)
        product_mappings = r.json()
    assert any(m["product_id"] == product_id for m in trend_detail["mapped_products"]), (
        f"FAIL: mapping not visible on Trend Detail: {trend_detail['mapped_products']}"
    )
    assert any(m["trend_id"] == str(trend_id) for m in product_mappings), (
        f"FAIL: mapping not visible on Product Detail: {product_mappings}"
    )
    print("PASS: the mapping appears on both Trend Detail (GET /trends/{id}) and Product Detail (GET /products/{id}/trend-mappings)")

    # === Part 4: score_trend_relevance -> deterministic, versioned ===========

    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        assert active_rule is not None, "FAIL: no active scoring_rules version — BR-018 requires one at all times"
        rules_version, rules_params = active_rule.version, active_rule.params_json

    first_run = await _score_org(org_id, rules_version, rules_params)
    assert first_run["scored"] >= 1, f"FAIL: expected >=1 (trend, org) pair scored, got {first_run}"

    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        first_score = await db.scalar(
            select(TrendRelevanceScore)
            .where(TrendRelevanceScore.trend_id == trend_id, TrendRelevanceScore.organization_id == uuid.UUID(org_id))
            .order_by(TrendRelevanceScore.computed_at.desc())
            .limit(1)
        )
        assert first_score is not None, "FAIL: no trend_relevance_scores row was written"
        assert first_score.scoring_rules_version == rules_version, (
            f"FAIL: expected scoring_rules_version='{rules_version}', got {first_score.scoring_rules_version}"
        )
    print(
        f"PASS: scored — trend_strength={first_score.trend_strength:.2f}, "
        f"client_relevance={first_score.client_relevance:.2f}, version={first_score.scoring_rules_version}"
    )

    # Re-run: every LLM-backed input should now be cached on the rows, so
    # this second run is pure deterministic arithmetic over unchanged data.
    await asyncio.sleep(1)  # ensure a distinct computed_at from the first run
    second_run = await _score_org(org_id, rules_version, rules_params)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        second_score = await db.scalar(
            select(TrendRelevanceScore)
            .where(TrendRelevanceScore.trend_id == trend_id, TrendRelevanceScore.organization_id == uuid.UUID(org_id))
            .order_by(TrendRelevanceScore.computed_at.desc())
            .limit(1)
        )
    assert second_score.trend_strength == first_score.trend_strength, (
        f"FAIL: trend_strength changed on re-run with unchanged inputs: {first_score.trend_strength} -> {second_score.trend_strength}"
    )
    assert second_score.client_relevance == first_score.client_relevance, (
        f"FAIL: client_relevance changed on re-run with unchanged inputs: {first_score.client_relevance} -> {second_score.client_relevance}"
    )
    print(
        f"PASS: fixed inputs reproduce identical scores on re-run "
        f"(trend_strength={second_score.trend_strength:.2f}, client_relevance={second_score.client_relevance:.2f}), "
        f"tagged with scoring_rules_version='{second_score.scoring_rules_version}'"
    )

    print("\nAll Sprint 5-6 client graph / relevance smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    # set_tenant() is required here even though this is "just cleanup": every
    # RLS-protected table below (trend_product_mapping, trend_relevance_scores,
    # client_graph_versions, products, users, business_profiles) silently
    # deletes ZERO rows without it — comparing organization_id against a NULL
    # app.current_org, not an error — which then surfaced as a foreign key
    # violation on the Trend delete (trend_product_mapping's row was still
    # there) that rolled back the *entire* transaction, undoing even this
    # block's non-RLS deletes too. Hit for real, not a hypothetical.
    org_uuid = uuid.UUID(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        # By organization_id, not just this run's synthetic trend_id: the
        # test product's description is similar enough to the REAL
        # "recovery sandals" trend (persisted from earlier ingestion
        # testing, not test residue) that map_products_to_trends mapped
        # it too — a trend_id-only delete left that second mapping
        # in place, which then blocked deleting the product via FK
        # (hit for real). This never touches the real trend itself,
        # only this org's mapping rows pointing at it.
        await db.execute(TrendProductMapping.__table__.delete().where(TrendProductMapping.organization_id == org_uuid))
        await db.execute(TrendRelevanceScore.__table__.delete().where(TrendRelevanceScore.organization_id == org_uuid))
        await db.execute(TrendLifecycleEvent.__table__.delete().where(TrendLifecycleEvent.trend_id == trend_id))
        await db.execute(TrendMetric.__table__.delete().where(TrendMetric.trend_id == trend_id))
        await db.execute(RawSignal.__table__.delete().where(RawSignal.trend_id == trend_id))
        await db.execute(Trend.__table__.delete().where(Trend.id == trend_id))

        await db.execute(ClientGraphVersion.__table__.delete().where(ClientGraphVersion.organization_id == org_uuid))
        await db.execute(Product.__table__.delete().where(Product.organization_id == org_uuid))
        await db.execute(User.__table__.delete().where(User.organization_id == org_uuid))
        await db.execute(BusinessProfile.__table__.delete().where(BusinessProfile.organization_id == org_uuid))
        await db.commit()

    # app_user (fresh_worker_session's role) only ever got SELECT/INSERT/
    # UPDATE on organizations, never DELETE (Sprint 0's least-privilege
    # setup — deleting an org isn't a runtime app operation) — same reason
    # auth_smoke_test.py and onboarding_catalog_smoke_test.py both clean up
    # their orgs through the admin connection, not fresh_worker_session().
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute("DELETE FROM organizations WHERE id = $1", org_uuid)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
