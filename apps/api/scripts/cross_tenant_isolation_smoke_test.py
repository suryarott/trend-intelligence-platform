"""§40's "Data Isolation" acceptance criterion, verbatim: "Given two
organizations A and B, a user authenticated as A can never retrieve B's
products, opportunities, or feedback via any endpoint (verified by
automated cross-tenant test suite)."

scripts/rls_smoke_test.py already proves this at the DB layer (RLS
policies directly). This proves it at the HTTP layer instead — org A's
real bearer token, against org B's real resource ids, over the actual
API a browser would use — which is what the acceptance criterion
literally asks for ("via any endpoint"), not a DB-level check restated.

No `feedback` table/endpoint exists yet (out of this sprint's scope — see
README's Sprint 9 section), so that third resource isn't checked here.
Sprint 10 widens coverage from products/opportunities (Sprint 9) to every
other tenant-scoped router this codebase has grown since: business
profiles (route-path-based 403, not just RLS-backed 404 — a distinct
enforcement pattern worth its own check), alert rules, and reports/
scheduled reports — sweeping every remaining §40 "any endpoint" surface,
per Sprint 10's own "RLS audit across every tenant table" builds item.

Run inside the compose stack:

    docker compose exec api python -m scripts.cross_tenant_isolation_smoke_test
"""

import asyncio
import uuid

import asyncpg
import httpx

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.models import (
    AlertHistory,
    AlertRule,
    BusinessProfile,
    ClientGraphVersion,
    GeneratedReport,
    Product,
    ScheduledReport,
    User,
)

BASE_URL = "http://localhost:8000"


async def _signup(client: httpx.AsyncClient, org_name: str) -> dict:
    email = f"isolation-{uuid.uuid4()}@example.com"
    r = await client.post("/auth/dev-login", json={"email": email})
    identity_token = r.json()["identity_token"]
    r = await client.post(
        "/auth/signup", json={"organization_name": org_name}, headers={"Authorization": f"Bearer {identity_token}"}
    )
    assert r.status_code == 200, f"FAIL: signup -> {r.status_code} {r.text}"
    return r.json()


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        session_a = await _signup(client, "Isolation Test Org A")
        session_b = await _signup(client, "Isolation Test Org B")
        headers_a = {"Authorization": f"Bearer {session_a['access_token']}"}
        headers_b = {"Authorization": f"Bearer {session_b['access_token']}"}
        org_a_id, org_b_id = session_a["organization_id"], session_b["organization_id"]
    print(f"PASS: two real orgs signed up (A={org_a_id}, B={org_b_id})")

    # === org B creates a product; org A must never see it =====================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post("/products", json={"name": "Org B Secret Product"}, headers=headers_b)
        assert r.status_code == 201, f"FAIL: create product -> {r.status_code} {r.text}"
        product_b_id = r.json()["id"]

        # 1. Org A's own product list never contains org B's product.
        r = await client.get("/products", headers=headers_a)
        assert all(p["id"] != product_b_id for p in r.json()), "FAIL: org A's product list leaked org B's product"

        # 2. Org A fetching org B's product by id directly -> 404, not the real row.
        r = await client.get(f"/products/{product_b_id}", headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A read org B's product directly — got {r.status_code}: {r.text}"

        # 3. Org A trying to WRITE to org B's product by id -> 404, not a silent no-op success.
        r = await client.patch(f"/products/{product_b_id}", json={"name": "Hijacked"}, headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A modified org B's product — got {r.status_code}: {r.text}"

        # 4. Org A deleting org B's product by id -> 404, product must survive.
        r = await client.delete(f"/products/{product_b_id}", headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A deleted org B's product — got {r.status_code}: {r.text}"
        r = await client.get(f"/products/{product_b_id}", headers=headers_b)
        assert r.status_code == 200, "FAIL: org B's product was actually deleted by org A's request"
    print("PASS: org A can never read, list, modify, or delete org B's product via /products (list/GET/PATCH/DELETE)")

    # === opportunities: org A's list/detail calls never see org B's rows ======
    # Neither org has any real opportunity yet (no detection/scoring pipeline
    # run for these fresh orgs) — what's checked is that org A's own
    # /opportunities calls are correctly scoped to nothing-of-B's, i.e. an
    # empty, not-cross-contaminated result, plus a 404 (not another org's
    # row) for a random id under org A's own token.
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/opportunities", headers=headers_a)
        assert r.status_code == 200 and r.json() == [], f"FAIL: org A's opportunity list wasn't empty: {r.json()}"
        r = await client.get(f"/opportunities/{uuid.uuid4()}", headers=headers_a)
        assert r.status_code == 404, f"FAIL: expected 404 for a nonexistent/foreign opportunity id, got {r.status_code}"
    print("PASS: org A's /opportunities calls never surface another org's rows (RLS-scoped to empty, not leaked)")

    # === business profiles: route-path-based 403, not RLS-backed 404 ==========
    # business_profiles.py checks org_id-in-path against the caller's own
    # org BEFORE ever touching the DB (_ensure_own_org) — a different
    # enforcement mechanism than the row-id + RLS pattern every other
    # router here uses, worth its own explicit proof.
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.put(
            f"/business-profiles/{org_b_id}", json={"audience_description": "Org B's real audience"}, headers=headers_b
        )
        assert r.status_code == 200, f"FAIL: org B updating its own profile -> {r.status_code} {r.text}"

        r = await client.get(f"/business-profiles/{org_b_id}", headers=headers_a)
        assert r.status_code == 403, f"FAIL: org A read org B's business profile — got {r.status_code}: {r.text}"

        r = await client.put(
            f"/business-profiles/{org_b_id}", json={"audience_description": "Hijacked"}, headers=headers_a
        )
        assert r.status_code == 403, f"FAIL: org A wrote org B's business profile — got {r.status_code}: {r.text}"

        r = await client.get(f"/business-profiles/{org_b_id}", headers=headers_b)
        assert r.json()["audience_description"] == "Org B's real audience", "FAIL: org B's profile was actually overwritten by org A's request"
    print("PASS: org A gets 403 (not org B's data) on GET/PUT /business-profiles/{org_b_id} — path-based check, not just RLS")

    # === alert rules: row-id + RLS pattern again, on a newer router ============
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post(
            "/alerts",
            json={"name": "Org B's rule", "rule_json": {"metric": "opportunity", "operator": ">", "threshold": 50}, "channel": "email"},
            headers=headers_b,
        )
        assert r.status_code == 201, f"FAIL: create alert rule -> {r.status_code} {r.text}"
        rule_b_id = r.json()["id"]

        r = await client.get("/alerts", headers=headers_a)
        assert all(rule["id"] != rule_b_id for rule in r.json()), "FAIL: org A's alert rule list leaked org B's rule"

        r = await client.put(f"/alerts/{rule_b_id}", json={"active": False}, headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A disabled org B's alert rule — got {r.status_code}: {r.text}"

        r = await client.delete(f"/alerts/{rule_b_id}", headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A deleted org B's alert rule — got {r.status_code}: {r.text}"

        r = await client.get("/alerts", headers=headers_b)
        assert any(rule["id"] == rule_b_id and rule["active"] for rule in r.json()), "FAIL: org B's rule was altered/removed by org A's requests"
    print("PASS: org A can never list, edit, or delete org B's alert rule via /alerts")

    # === reports: schedule + a generated report, both row-id + RLS ============
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post("/reports/schedule", json={"day_of_week": 0, "hour": 8}, headers=headers_b)
        assert r.status_code == 201, f"FAIL: create schedule -> {r.status_code} {r.text}"
        schedule_b_id = r.json()["id"]

        r = await client.post("/reports/generate", headers=headers_b)
        assert r.status_code == 201, f"FAIL: generate report -> {r.status_code} {r.text}"
        report_b_id = r.json()["id"]

        r = await client.put(f"/reports/schedule/{schedule_b_id}", params={"active": "false"}, headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A paused org B's report schedule — got {r.status_code}: {r.text}"

        r = await client.get(f"/reports/{report_b_id}", headers=headers_a)
        assert r.status_code == 404, f"FAIL: org A read org B's generated report — got {r.status_code}: {r.text}"

        r = await client.get("/reports", headers=headers_a)
        assert r.json()["schedule"] is None and r.json()["past_reports"] == [], "FAIL: org A's /reports overview leaked org B's data"
    print("PASS: org A can never read org B's generated report or edit org B's report schedule via /reports")

    # === admin-role gate: a plain client token can never reach /admin/* ========
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.get("/admin/organizations", headers=headers_a)
        assert r.status_code == 403, f"FAIL: a client_admin token reached /admin/organizations — got {r.status_code}"
    print("PASS: a client_admin token is rejected (403) by an admin-only endpoint")

    print("\nAll cross-tenant isolation smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
    for org_id in (org_a_id, org_b_id):
        org_uuid = uuid.UUID(org_id)
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            await db.execute(AlertHistory.__table__.delete().where(AlertHistory.organization_id == org_uuid))
            await db.execute(AlertRule.__table__.delete().where(AlertRule.organization_id == org_uuid))
            await db.execute(GeneratedReport.__table__.delete().where(GeneratedReport.organization_id == org_uuid))
            await db.execute(ScheduledReport.__table__.delete().where(ScheduledReport.organization_id == org_uuid))
            await db.execute(ClientGraphVersion.__table__.delete().where(ClientGraphVersion.organization_id == org_uuid))
            await db.execute(Product.__table__.delete().where(Product.organization_id == org_uuid))
            await db.execute(User.__table__.delete().where(User.organization_id == org_uuid))
            await db.execute(BusinessProfile.__table__.delete().where(BusinessProfile.organization_id == org_uuid))
            await db.commit()

    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        for org_id in (org_a_id, org_b_id):
            await conn.execute("DELETE FROM organizations WHERE id = $1", uuid.UUID(org_id))
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
