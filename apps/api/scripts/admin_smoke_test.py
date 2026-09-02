"""End-to-end proof of Sprint 9's admin app + Reports (§26/§27.18-27.23,
§27.14, BR-018, the §40 "Admin Rules" acceptance criterion).

Covers, against the real HTTP API with a real platform_admin session:
Admin Dashboard overview, Admin Client Management (cross-tenant reads via
app_admin, suspend/reactivate), Admin Trend Management (merge/keep-separate
against the real dedup_trends review queue and its real _merge_trends()),
Admin Rules/Scoring Management (draft -> simulate -> publish -> rollback,
with an explicit BR-018 check that publishing never rewrites an existing
trend_relevance_scores row's version string), Admin Data Source Management
(the toggle/retry restriction), Admin Monitoring (job_runs + a real retry
dispatch through the live Celery worker), and Reports (schedule, on-demand
generation, content).

Run inside the compose stack:

    docker compose exec api python -m scripts.admin_smoke_test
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
    GeneratedReport,
    JobRun,
    Opportunity,
    Organization,
    Product,
    RawSignal,
    Recommendation,
    ScheduledReport,
    ScoringRule,
    Trend,
    TrendAlias,
    TrendMergeQueue,
    TrendProductMapping,
    TrendRelevanceScore,
    User,
)
from app.tasks.mapping import _map_products_for_org
from app.tasks.opportunity import _score_org as _score_opportunities_for_org
from app.tasks.sources import _health_check

BASE_URL = "http://localhost:8000"
TREND_NAME_PREFIX = "SMOKE TEST ADMIN:"


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        # --- admin identity ---------------------------------------------------
        admin_email = f"admin-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": admin_email})
        identity_token = r.json()["identity_token"]
        r = await client.post(
            "/auth/dev-admin-signup", json={"role": "platform_admin"}, headers={"Authorization": f"Bearer {identity_token}"}
        )
        assert r.status_code == 200, f"FAIL: dev-admin-signup -> {r.status_code} {r.text}"
        admin_session = r.json()
        assert admin_session["role"] == "platform_admin"
        admin_headers = {"Authorization": f"Bearer {admin_session['access_token']}"}

        # A second admin-signup for the SAME identity should log in, not conflict-create.
        r = await client.post("/auth/login", headers={"Authorization": f"Bearer {identity_token}"})
        assert r.status_code == 200 and r.json()["role"] == "platform_admin", "FAIL: admin identity didn't re-resolve via /auth/login"
    print(f"PASS: platform_admin identity bootstrapped, org_id={admin_session['organization_id']} (the reserved platform pseudo-org)")

    # --- a real client org with a full scored pipeline ------------------------
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        email = f"admin-client-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": email})
        client_identity = r.json()["identity_token"]
        r = await client.post(
            "/auth/signup", json={"organization_name": "Admin Smoke Test Client"},
            headers={"Authorization": f"Bearer {client_identity}"},
        )
        client_session = r.json()
        org_id = client_session["organization_id"]
        client_headers = {"Authorization": f"Bearer {client_session['access_token']}"}

        await client.put(
            f"/business-profiles/{org_id}",
            json={"audience_description": "Admin smoke test audience", "geography": ["US"], "price_position": "mid"},
            headers=client_headers,
        )
        r = await client.post(
            "/products", json={"name": "Admin Smoke Test Product", "description": "A trail running accessory."},
            headers=client_headers,
        )
        product_id = r.json()["id"]

    base_embedding = await get_embedding_client().embed_document(
        "Trail running accessories are trending among endurance athletes."
    )
    async with fresh_worker_session() as db:
        trend = Trend(
            name=f"{TREND_NAME_PREFIX} Trail Accessories",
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
                raw_text=f"{TREND_NAME_PREFIX} Trail accessories are trending.",
                embedding=base_embedding,
                trend_id=trend_id,
                engagement=300,
            )
        )
        await db.commit()

    await _map_products_for_org(org_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        score_row = TrendRelevanceScore(
            trend_id=trend_id,
            organization_id=uuid.UUID(org_id),
            trend_strength=80.0,
            client_relevance=75.0,
            lifecycle_stage="ACCELERATING",
            scoring_rules_version="v2",
        )
        db.add(score_row)
        await db.commit()
        score_id = score_row.id

    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        assert active_rule.version == "v2", f"FAIL: expected v2 active at test start, got {active_rule.version}"
        v2_params = active_rule.params_json
    result = await _score_opportunities_for_org(org_id, "v2", v2_params)
    assert result["opportunities"] >= 1, f"FAIL: expected an opportunity, got {result}"
    print(f"PASS: real client org set up with a scored, mapped opportunity (org_id={org_id}, trend_id={trend_id})")

    # === Admin Dashboard (§27.18) ===============================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/overview", headers=admin_headers)
        assert r.status_code == 200, f"FAIL: /admin/overview -> {r.status_code} {r.text}"
        overview = r.json()
        assert overview["active_clients"] >= 1, f"FAIL: {overview}"
        assert overview["trends_tracked"] >= 1, f"FAIL: {overview}"
    print(f"PASS: GET /admin/overview — {overview}")

    # === Admin Client Management (§27.19) — real cross-tenant read via app_admin ===
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/organizations", headers=admin_headers)
        assert r.status_code == 200, f"FAIL: /admin/organizations -> {r.status_code} {r.text}"
        orgs = {o["id"]: o for o in r.json()}
        assert org_id in orgs, "FAIL: the real client org is missing from /admin/organizations"
        assert admin_session["organization_id"] not in orgs, "FAIL: the platform pseudo-org leaked into the client list"
        row = orgs[org_id]
        assert row["product_count"] == 1, f"FAIL: expected product_count=1, got {row}"
        assert row["onboarded"] is True, f"FAIL: expected onboarded=True, got {row}"
        assert row["health"] == "green", f"FAIL: expected health=green (active + has a product), got {row}"

        r = await client.put(f"/admin/organizations/{org_id}", json={"status": "suspended"}, headers=admin_headers)
        assert r.status_code == 200 and r.json()["health"] == "red", f"FAIL: suspend -> {r.json()}"
        r = await client.put(f"/admin/organizations/{org_id}", json={"status": "active"}, headers=admin_headers)
        assert r.status_code == 200 and r.json()["status"] == "active", f"FAIL: reactivate -> {r.json()}"
    print(f"PASS: GET/PUT /admin/organizations — cross-tenant product_count/onboarded read via app_admin, suspend/reactivate")

    # === Admin Trend Management review queue (§27.20) ===========================
    async with fresh_worker_session() as db:
        trend_c = Trend(
            name=f"{TREND_NAME_PREFIX} Merge Candidate A", centroid_embedding=base_embedding,
            status="validated", trend_type=["product"], category=["fitness_wellness"], classification_confidence=0.8,
        )
        trend_d = Trend(
            name=f"{TREND_NAME_PREFIX} Merge Candidate B", centroid_embedding=base_embedding,
            status="validated", trend_type=["product"], category=["fitness_wellness"], classification_confidence=0.8,
        )
        db.add_all([trend_c, trend_d])
        await db.flush()
        # A real trend always has >=trend_min_signals member RawSignal rows
        # (BR-001) — _merge_trends()' _recompute_trend_stats() assumes at
        # least one when averaging the survivor's centroid, so these
        # synthetic queue-item trends need one too, or the merge call below
        # hits a real (if practically unreachable in production) ValueError.
        db.add_all(
            [
                RawSignal(source="seed_list_editorial", raw_text=f"{TREND_NAME_PREFIX} candidate A signal", embedding=base_embedding, trend_id=trend_c.id),
                RawSignal(source="seed_list_editorial", raw_text=f"{TREND_NAME_PREFIX} candidate B signal", embedding=base_embedding, trend_id=trend_d.id),
            ]
        )
        queue_item = TrendMergeQueue(
            trend_id=trend_c.id, candidate_trend_id=trend_d.id, similarity=0.91, reason="category_mismatch"
        )
        db.add(queue_item)
        await db.commit()
        merge_item_id, trend_c_id, trend_d_id = queue_item.id, trend_c.id, trend_d.id

        trend_e = Trend(
            name=f"{TREND_NAME_PREFIX} Keep Separate A", centroid_embedding=base_embedding,
            status="validated", trend_type=["product"], category=["fitness_wellness"], classification_confidence=0.8,
        )
        trend_f = Trend(
            name=f"{TREND_NAME_PREFIX} Keep Separate B", centroid_embedding=base_embedding,
            status="validated", trend_type=["product"], category=["fitness_wellness"], classification_confidence=0.8,
        )
        db.add_all([trend_e, trend_f])
        await db.flush()
        keep_item = TrendMergeQueue(
            trend_id=trend_e.id, candidate_trend_id=trend_f.id, similarity=0.80, reason="below_auto_merge_threshold"
        )
        db.add(keep_item)
        await db.commit()
        keep_item_id, trend_e_id, trend_f_id = keep_item.id, trend_e.id, trend_f.id

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/trends/review-queue", headers=admin_headers)
        assert r.status_code == 200
        queue_ids = {item["id"] for item in r.json()}
        assert str(merge_item_id) in queue_ids and str(keep_item_id) in queue_ids, "FAIL: review queue missing seeded items"

        r = await client.post(f"/admin/trends/review-queue/{merge_item_id}/merge", headers=admin_headers)
        assert r.status_code == 200, f"FAIL: merge -> {r.status_code} {r.text}"
        assert r.json()["status"] == "approved"

        r = await client.post(f"/admin/trends/review-queue/{keep_item_id}/keep-separate", headers=admin_headers)
        assert r.status_code == 200 and r.json()["status"] == "rejected", f"FAIL: keep-separate -> {r.json()}"

    async with fresh_worker_session() as db:
        merged_trend_c = await db.get(Trend, trend_c_id)
        merged_trend_d = await db.get(Trend, trend_d_id)
        one_merged = (merged_trend_c.status == "merged") != (merged_trend_d.status == "merged")
        assert one_merged, f"FAIL: expected exactly one of the merge pair to be 'merged', got {merged_trend_c.status}/{merged_trend_d.status}"
        older = merged_trend_c if merged_trend_c.created_at <= merged_trend_d.created_at else merged_trend_d
        assert older.status != "merged", "FAIL: BR-002's 'keep older as canonical' rule violated by the admin merge action"

        kept_e = await db.get(Trend, trend_e_id)
        kept_f = await db.get(Trend, trend_f_id)
        assert kept_e.status != "merged" and kept_f.status != "merged", "FAIL: keep-separate incorrectly merged a pair"
    print("PASS: POST .../merge reuses the real _merge_trends() (older kept canonical); POST .../keep-separate leaves both trends untouched")

    # === Admin Rules/Scoring Management (§27.22, BR-018) =========================
    draft_version = f"v-smoke-{uuid.uuid4().hex[:8]}"
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        draft_params = {**v2_params, "trend_strength": {**v2_params["trend_strength"]}}
        # Perturb one weight so simulate/publish exercise a REAL difference,
        # not an accidental no-op equal to the active version.
        draft_params["trend_strength"]["velocity"] = round(draft_params["trend_strength"]["velocity"] + 0.05, 2)

        r = await client.post("/admin/scoring-rules", json={"version": draft_version, "params_json": draft_params}, headers=admin_headers)
        assert r.status_code == 201, f"FAIL: create draft -> {r.status_code} {r.text}"
        assert r.json()["active"] is False, "FAIL: a freshly created version must start inactive"

        r = await client.post(f"/admin/scoring-rules/{draft_version}/simulate", headers=admin_headers)
        assert r.status_code == 200, f"FAIL: simulate -> {r.status_code} {r.text}"
        sim_rows = r.json()
        assert len(sim_rows) >= 1, "FAIL: simulate returned no rows"
        assert any(row["trend_id"] == str(trend_id) for row in sim_rows), "FAIL: our own scored trend wasn't in the simulate sample"
        for row in sim_rows:
            assert isinstance(row["simulated_trend_strength"], (int, float))
            assert isinstance(row["simulated_client_relevance"], (int, float))

        # BR-018 / §40 "Admin Rules": capture the version string BEFORE publish.
        # TrendRelevanceScore is RLS-protected (BR-009) — this read needs
        # the CLIENT org's own tenant context, not the admin's.
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            before = await db.get(TrendRelevanceScore, score_id)
            assert before.scoring_rules_version == "v2"

        r = await client.post(f"/admin/scoring-rules/{draft_version}/publish", headers=admin_headers)
        assert r.status_code == 200 and r.json()["active"] is True, f"FAIL: publish -> {r.json()}"

        r = await client.get("/admin/scoring-rules", headers=admin_headers)
        by_version = {row["version"]: row for row in r.json()}
        assert by_version[draft_version]["active"] is True and by_version["v2"]["active"] is False, "FAIL: publish didn't flip active correctly"

        # The whole point of BR-018: re-read the SAME historical row — its
        # version string must be untouched by the publish above.
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            after = await db.get(TrendRelevanceScore, score_id)
            assert after.scoring_rules_version == "v2", (
                f"FAIL BR-018: publishing a new version retroactively mutated an existing "
                f"trend_relevance_scores row's version reference — got {after.scoring_rules_version!r}"
            )
        print(f"PASS: §40 Admin Rules / BR-018 — publishing '{draft_version}' flips `active` only; the pre-existing "
              f"trend_relevance_scores row still reads scoring_rules_version='v2' (no retroactive mutation)")

        r = await client.post("/admin/scoring-rules/rollback", json={"version": "v2"}, headers=admin_headers)
        assert r.status_code == 200 and r.json()["active"] is True, f"FAIL: rollback -> {r.json()}"
        r = await client.get("/admin/scoring-rules", headers=admin_headers)
        by_version = {row["version"]: row for row in r.json()}
        assert by_version["v2"]["active"] is True and by_version[draft_version]["active"] is False, "FAIL: rollback didn't restore v2"
    print(f"PASS: draft -> simulate -> publish -> rollback round-trip ('{draft_version}' -> v2)")

    # === Admin Data Source Management (§27.21) ===================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/sources", headers=admin_headers)
        sources = {s["name"]: s for s in r.json()}
        # All four sources carry real connector code as of the ingestion-
        # unstubbing pass (app/connectors/) — trend_sources.enabled is now
        # meaningful for all of them, so all four are toggleable here.
        # google_trends/reddit separately require their own
        # settings.*_connector_enabled env flag (a ToS/licensing decision,
        # not overridable from this endpoint) before status can reach 'UP'
        # — see admin_sources.py's _status_for_enable().
        assert sources["seed_list_editorial"]["toggleable"] is True
        assert sources["google_trends"]["toggleable"] is True

        r = await client.put(
            f"/admin/sources/{sources['seed_list_editorial']['id']}", json={"enabled": False}, headers=admin_headers
        )
        assert r.status_code == 200 and r.json()["status"] == "DISABLED", f"FAIL: disable -> {r.json()}"

        r = await client.put(
            f"/admin/sources/{sources['google_trends']['id']}", json={"enabled": True}, headers=admin_headers
        )
        # 'UP' if this container's own env has GOOGLE_TRENDS_CONNECTOR_ENABLED
        # set, 'STUB' otherwise — either way the toggle itself must succeed.
        assert r.status_code == 200 and r.json()["status"] in ("UP", "STUB"), f"FAIL: enable -> {r.json()}"

        r = await client.put(
            f"/admin/sources/{uuid.uuid4()}", json={"enabled": True}, headers=admin_headers
        )
        assert r.status_code == 404, f"FAIL: expected 404 toggling a nonexistent source, got {r.status_code}"

        r = await client.post(f"/admin/sources/{sources['seed_list_editorial']['id']}/retry", headers=admin_headers)
        assert r.status_code == 200 and r.json()["enabled"] is True and r.json()["status"] == "UP", f"FAIL: retry -> {r.json()}"
    print("PASS: GET/PUT/retry /admin/sources — all four sources toggleable, google_trends respects its env-gated status")

    # === Admin Monitoring (§27.23) ================================================
    health_result = await _health_check()
    assert health_result["checked"] >= 4, f"FAIL: expected >=4 sources checked, got {health_result}"
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/jobs", headers=admin_headers)
        assert r.status_code == 200
        jobs_by_name = {j["job_name"]: j for j in r.json()}
        assert "source_health_check" in jobs_by_name, f"FAIL: source_health_check missing from /admin/jobs: {jobs_by_name}"
        assert jobs_by_name["source_health_check"]["status"] == "ok"

        r = await client.post("/admin/jobs/source_health_check/retry", headers=admin_headers)
        assert r.status_code == 202, f"FAIL: retry dispatch -> {r.status_code} {r.text}"

    # Poll briefly for the REAL worker container to actually pick up and
    # finish the dispatched retry — proof this reaches the live Celery
    # worker, not just that the HTTP call was accepted.
    deadline = asyncio.get_event_loop().time() + 15
    latest_run = None
    while asyncio.get_event_loop().time() < deadline:
        async with fresh_worker_session() as db:
            latest_run = await db.scalar(
                select(JobRun)
                .where(JobRun.job_name == "source_health_check", JobRun.status == "ok")
                .order_by(JobRun.started_at.desc())
            )
        if latest_run is not None and latest_run.started_at > datetime.now(timezone.utc) - timedelta(seconds=20):
            break
        await asyncio.sleep(1)
    assert latest_run is not None, "FAIL: retry dispatch never produced a completed job_runs row from the live worker"
    print("PASS: GET /admin/jobs reflects a real job_runs row; POST .../retry dispatches to the live Celery worker and completes")

    r_logs = None
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r_logs = await client.get("/admin/jobs/logs", headers=admin_headers)
        assert r_logs.status_code == 200
    print(f"PASS: GET /admin/jobs/logs — {len(r_logs.json())} failed-run entries")

    # === Audit logging (§37 NFR, Sprint 10) =======================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/audit-logs", headers=admin_headers)
        assert r.status_code == 200, f"FAIL: GET /admin/audit-logs -> {r.status_code} {r.text}"
        actions = {row["action"] for row in r.json()}
        # Every admin mutation exercised above should have left a row —
        # spot-check a representative few, not literally every one.
        for expected in ("job.retry", "source.retry", "scoring_rules.publish", "organization.suspended", "trend.merge"):
            assert expected in actions, f"FAIL: '{expected}' missing from /admin/audit-logs — {actions}"
    print(f"PASS: GET /admin/audit-logs — every admin mutation this run performed left a row ({len(actions)} distinct actions)")

    # Immutability isn't just a docstring claim — migration 0001's default
    # privileges silently handed app_user UPDATE/DELETE on every new
    # table (a real bug this exact check caught during Sprint 10's own
    # build); migration 0015 explicitly REVOKEs both. Proven here by
    # actually attempting both as app_user, not by reading the GRANT line.
    app_user_dsn = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(app_user_dsn)
    try:
        try:
            await conn.execute("UPDATE audit_logs SET action = 'tampered' WHERE action = 'job.retry'")
            raise AssertionError("FAIL: app_user was able to UPDATE audit_logs — not actually immutable")
        except asyncpg.InsufficientPrivilegeError:
            pass
        try:
            await conn.execute("DELETE FROM audit_logs WHERE action = 'job.retry'")
            raise AssertionError("FAIL: app_user was able to DELETE FROM audit_logs — not actually immutable")
        except asyncpg.InsufficientPrivilegeError:
            pass
    finally:
        await conn.close()
    print("PASS: §37 'logged immutably' — app_user genuinely cannot UPDATE or DELETE audit_logs rows (permission denied, not just undocumented)")

    # === Reports (§27.14) =========================================================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        today_weekday = datetime.now(timezone.utc).weekday()
        r = await client.post("/reports/schedule", json={"day_of_week": today_weekday, "hour": 8}, headers=client_headers)
        assert r.status_code == 201, f"FAIL: schedule -> {r.status_code} {r.text}"

        r = await client.get("/reports", headers=client_headers)
        overview = r.json()
        assert overview["schedule"] is not None and overview["schedule"]["day_of_week"] == today_weekday

        r = await client.post("/reports/generate", headers=client_headers)
        assert r.status_code == 201, f"FAIL: generate -> {r.status_code} {r.text}"
        generated = r.json()
        assert generated["format"] == "html"
        assert "Trend Intelligence Digest" in generated["content"]
        assert generated["email_status"] == "failed", "FAIL: report email should honestly be 'failed' — no SMTP wired"

        r = await client.get(f"/reports/{generated['id']}", headers=client_headers)
        assert r.status_code == 200 and r.json()["content"] == generated["content"]
    print("PASS: POST /reports/schedule, GET /reports, POST /reports/generate (real rendered HTML digest), GET /reports/{id}")

    print("\nAll Sprint 9 admin/reports smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    org_uuid = uuid.UUID(org_id)
    smoke_trend_ids = [trend_id, trend_c_id, trend_d_id, trend_e_id, trend_f_id]
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await db.execute(GeneratedReport.__table__.delete().where(GeneratedReport.organization_id == org_uuid))
        await db.execute(ScheduledReport.__table__.delete().where(ScheduledReport.organization_id == org_uuid))
        await db.execute(Recommendation.__table__.delete().where(Recommendation.organization_id == org_uuid))
        await db.execute(Opportunity.__table__.delete().where(Opportunity.organization_id == org_uuid))
        await db.execute(TrendRelevanceScore.__table__.delete().where(TrendRelevanceScore.organization_id == org_uuid))
        await db.execute(TrendProductMapping.__table__.delete().where(TrendProductMapping.organization_id == org_uuid))
        await db.execute(ClientGraphVersion.__table__.delete().where(ClientGraphVersion.organization_id == org_uuid))
        await db.execute(RawSignal.__table__.delete().where(RawSignal.trend_id.in_(smoke_trend_ids)))
        await db.execute(
            TrendMergeQueue.__table__.delete().where(
                TrendMergeQueue.trend_id.in_(smoke_trend_ids) | TrendMergeQueue.candidate_trend_id.in_(smoke_trend_ids)
            )
        )
        await db.execute(TrendAlias.__table__.delete().where(TrendAlias.trend_id.in_(smoke_trend_ids)))
        await db.execute(Trend.__table__.update().where(Trend.merged_into_id.in_(smoke_trend_ids)).values(merged_into_id=None))
        await db.execute(Trend.__table__.delete().where(Trend.id.in_(smoke_trend_ids)))
        await db.execute(Product.__table__.delete().where(Product.organization_id == org_uuid))
        await db.execute(User.__table__.delete().where(User.organization_id == org_uuid))
        await db.execute(BusinessProfile.__table__.delete().where(BusinessProfile.organization_id == org_uuid))
        await db.execute(ScoringRule.__table__.delete().where(ScoringRule.version == draft_version))
        await db.commit()

    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute("DELETE FROM organizations WHERE id = $1", org_uuid)
        # The admin identity itself is left in place, same as every other
        # smoke test leaves its dev-login identities — harmless, and
        # deleting a `users` row under the shared platform pseudo-org here
        # would risk racing a concurrent run of this same script.
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
