"""Sprint 10 — §34 Roles and Permissions, the client-scope columns
(client_admin / client_manager / viewer), retrofitted onto the existing
Sprint 1-8 client routers (app/auth/dependencies.py's CLIENT_EDITOR_ROLES/
CLIENT_ADMIN_ONLY).

No Team Management screen/endpoint exists yet to invite a client_manager
or viewer user through the app (§26 screen 17 — see README's Sprint 10
section), so this test creates them directly via the DB, exactly the row
shape a future invite flow would insert — then logs each in for real
through /auth/login (not /auth/signup, which always creates a fresh
client_admin + new org) to get a genuine, correctly-scoped session token,
and drives every gated endpoint over real HTTP.

Run inside the compose stack:

    docker compose exec api python -m scripts.client_role_matrix_smoke_test
"""

import asyncio
import uuid

import asyncpg
import httpx
from sqlalchemy import select

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.models import AlertHistory, AlertRule, BusinessProfile, ClientGraphVersion, GeneratedReport, Product, Role, ScheduledReport, User

BASE_URL = "http://localhost:8000"


async def _login(client: httpx.AsyncClient, email: str) -> dict:
    r = await client.post("/auth/dev-login", json={"email": email})
    identity_token = r.json()["identity_token"]
    r = await client.post("/auth/login", headers={"Authorization": f"Bearer {identity_token}"})
    assert r.status_code == 200, f"FAIL: login for {email} -> {r.status_code} {r.text}"
    return r.json()


async def main() -> None:
    admin_email = f"role-matrix-admin-{uuid.uuid4()}@example.com"
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post("/auth/dev-login", json={"email": admin_email})
        identity_token = r.json()["identity_token"]
        r = await client.post(
            "/auth/signup", json={"organization_name": "Role Matrix Test Org"},
            headers={"Authorization": f"Bearer {identity_token}"},
        )
        assert r.status_code == 200, f"FAIL: signup -> {r.status_code} {r.text}"
        admin_session = r.json()
        org_id = admin_session["organization_id"]
        admin_headers = {"Authorization": f"Bearer {admin_session['access_token']}"}
    print(f"PASS: client_admin signed up for real (org_id={org_id})")

    # === directly insert a client_manager and a viewer user, same org =====
    manager_email = f"role-matrix-manager-{uuid.uuid4()}@example.com"
    viewer_email = f"role-matrix-viewer-{uuid.uuid4()}@example.com"
    # Must match issue_dev_identity_token()'s exact formula (app/auth/
    # identity.py) — that's what /auth/dev-login will hand back as `sub`
    # for these emails, and /auth/login looks a user up by this value.
    manager_auth_id = f"dev_{uuid.uuid5(uuid.NAMESPACE_DNS, manager_email)}"
    viewer_auth_id = f"dev_{uuid.uuid5(uuid.NAMESPACE_DNS, viewer_email)}"
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        manager_role = await db.scalar(select(Role).where(Role.name == "client_manager"))
        viewer_role = await db.scalar(select(Role).where(Role.name == "viewer"))
        assert manager_role is not None and viewer_role is not None, "FAIL: client_manager/viewer roles not seeded"
        db.add(User(organization_id=uuid.UUID(org_id), email=manager_email, external_auth_id=manager_auth_id, role_id=manager_role.id))
        db.add(User(organization_id=uuid.UUID(org_id), email=viewer_email, external_auth_id=viewer_auth_id, role_id=viewer_role.id))
        await db.commit()

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        manager_session = await _login(client, manager_email)
        viewer_session = await _login(client, viewer_email)
    assert manager_session["role"] == "client_manager" and viewer_session["role"] == "viewer"
    manager_headers = {"Authorization": f"Bearer {manager_session['access_token']}"}
    viewer_headers = {"Authorization": f"Bearer {viewer_session['access_token']}"}
    print("PASS: client_manager and viewer identities created (DB-direct, as a future invite flow would) and logged in for real")

    # === "Manage own org settings" — client_admin only ========================
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.patch("/organizations/me", json={"industry": "Fitness"}, headers=admin_headers)
        assert r.status_code == 200, f"FAIL: client_admin PATCH /organizations/me -> {r.status_code} {r.text}"
        r = await client.patch("/organizations/me", json={"industry": "Hijacked"}, headers=manager_headers)
        assert r.status_code == 403, f"FAIL: client_manager should be 403 on org settings, got {r.status_code}"
        r = await client.patch("/organizations/me", json={"industry": "Hijacked"}, headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 on org settings, got {r.status_code}"
    print("PASS: 'Manage own org settings' — client_admin ✅, client_manager ❌, viewer ❌")

    # === "Edit business profile" — client_admin + client_manager ==============
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.put(f"/business-profiles/{org_id}", json={"audience_description": "by manager"}, headers=manager_headers)
        assert r.status_code == 200, f"FAIL: client_manager PUT business profile -> {r.status_code} {r.text}"
        r = await client.put(f"/business-profiles/{org_id}", json={"audience_description": "by viewer"}, headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 editing business profile, got {r.status_code}"
    print("PASS: 'Edit business profile' — client_admin/client_manager ✅, viewer ❌")

    # === "Upload/edit product catalog" — client_admin + client_manager ========
    product_id = None
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post("/products", json={"name": "Manager's Product"}, headers=manager_headers)
        assert r.status_code == 201, f"FAIL: client_manager create product -> {r.status_code} {r.text}"
        product_id = r.json()["id"]

        r = await client.post("/products", json={"name": "Viewer's Product"}, headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 creating a product, got {r.status_code}"

        r = await client.patch(f"/products/{product_id}", json={"name": "Renamed"}, headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 editing a product, got {r.status_code}"

        r = await client.delete(f"/products/{product_id}", headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 deleting a product, got {r.status_code}"

        # But every role can still VIEW the catalog — §34's "View
        # dashboard/trends/opportunities" row is ✅ for all three.
        r = await client.get("/products", headers=viewer_headers)
        assert r.status_code == 200 and any(p["id"] == product_id for p in r.json()), "FAIL: viewer couldn't even list products"
    print("PASS: 'Upload/edit product catalog' — client_admin/client_manager ✅, viewer ❌ (but viewer can still list/view)")

    # === "Configure alerts/reports" — client_admin + client_manager ===========
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        r = await client.post(
            "/alerts", json={"name": "Manager's rule", "rule_json": {"metric": "opportunity", "operator": ">", "threshold": 50}, "channel": "email"},
            headers=manager_headers,
        )
        assert r.status_code == 201, f"FAIL: client_manager create alert rule -> {r.status_code} {r.text}"
        rule_id = r.json()["id"]

        r = await client.post(
            "/alerts", json={"name": "Viewer's rule", "rule_json": {"metric": "opportunity", "operator": ">", "threshold": 50}, "channel": "email"},
            headers=viewer_headers,
        )
        assert r.status_code == 403, f"FAIL: viewer should be 403 creating an alert rule, got {r.status_code}"

        r = await client.delete(f"/alerts/{rule_id}", headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 deleting an alert rule, got {r.status_code}"

        r = await client.get("/alerts", headers=viewer_headers)
        assert r.status_code == 200, f"FAIL: viewer should still be able to list alert rules, got {r.status_code}"

        r = await client.post("/reports/schedule", json={"day_of_week": 0, "hour": 8}, headers=viewer_headers)
        assert r.status_code == 403, f"FAIL: viewer should be 403 scheduling a report, got {r.status_code}"
        r = await client.post("/reports/schedule", json={"day_of_week": 0, "hour": 8}, headers=manager_headers)
        assert r.status_code == 201, f"FAIL: client_manager schedule a report -> {r.status_code} {r.text}"

        r = await client.get("/reports", headers=viewer_headers)
        assert r.status_code == 200, f"FAIL: viewer should still be able to view reports ('Export reports' is ✅ for viewer too), got {r.status_code}"
    print("PASS: 'Configure alerts/reports' — client_admin/client_manager ✅, viewer ❌ (viewer can still view/list, 'Export reports' ✅)")

    print("\nAll §34 client role matrix smoke tests passed.")

    # --- cleanup -------------------------------------------------------------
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
        await conn.execute("DELETE FROM organizations WHERE id = $1", org_uuid)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
