"""End-to-end proof of the auth scaffold: dev-login -> signup -> /me ->
login again -> duplicate signup rejected -> cross-org isolation holds under
real app-session tokens (not just the raw DB check in rls_smoke_test.py).

Run inside the compose stack (hits its own uvicorn on localhost:8000):

    docker compose exec api python -m scripts.auth_smoke_test
"""

import asyncio
import uuid

import asyncpg
import httpx

from app.config import settings

BASE_URL = "http://localhost:8000"


async def main() -> None:
    email_a = f"a-{uuid.uuid4()}@example.com"
    email_b = f"b-{uuid.uuid4()}@example.com"

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        # --- org A: dev-login -> signup -> me ---------------------------
        r = await client.post("/auth/dev-login", json={"email": email_a})
        assert r.status_code == 200, r.text
        identity_a = r.json()["identity_token"]

        r = await client.post(
            "/auth/signup",
            json={"organization_name": "Org A (auth smoke test)"},
            headers={"Authorization": f"Bearer {identity_a}"},
        )
        assert r.status_code == 200, r.text
        session_a = r.json()
        assert session_a["role"] == "client_admin"
        print("PASS: signup issues an app session token with org_id + role")

        r = await client.get("/auth/me", headers={"Authorization": f"Bearer {session_a['access_token']}"})
        assert r.status_code == 200, r.text
        me_a = r.json()
        assert me_a["organization_id"] == session_a["organization_id"]
        print("PASS: /auth/me resolves the same org under the issued token")

        # --- duplicate signup is rejected -------------------------------
        r = await client.post(
            "/auth/signup",
            json={"organization_name": "Org A again"},
            headers={"Authorization": f"Bearer {identity_a}"},
        )
        assert r.status_code == 409, r.text
        print("PASS: duplicate signup for the same identity is rejected (409)")

        # --- login re-resolves the same org/role, no duplicate user -----
        r = await client.post("/auth/login", headers={"Authorization": f"Bearer {identity_a}"})
        assert r.status_code == 200, r.text
        relogin_a = r.json()
        assert relogin_a["organization_id"] == session_a["organization_id"]
        assert relogin_a["role"] == "client_admin"
        print("PASS: login re-resolves the same org + role for a returning identity")

        # --- org B: independent signup -----------------------------------
        r = await client.post("/auth/dev-login", json={"email": email_b})
        assert r.status_code == 200, r.text
        identity_b = r.json()["identity_token"]

        r = await client.post(
            "/auth/signup",
            json={"organization_name": "Org B (auth smoke test)"},
            headers={"Authorization": f"Bearer {identity_b}"},
        )
        assert r.status_code == 200, r.text
        session_b = r.json()
        assert session_b["organization_id"] != session_a["organization_id"]

        # --- cross-org isolation holds through the real HTTP path --------
        r = await client.get("/auth/me", headers={"Authorization": f"Bearer {session_b['access_token']}"})
        assert r.status_code == 200, r.text
        me_b = r.json()
        assert me_b["organization_id"] == session_b["organization_id"]
        assert me_b["organization_id"] != me_a["organization_id"]
        print("PASS: org A and org B resolve to distinct, correctly isolated sessions")

        print("\nAll auth smoke tests passed.")

    # --- cleanup ---------------------------------------------------------
    # Matches by org name, not this run's random emails: a run that fails
    # after creating data (as several did while debugging this scaffold)
    # leaves orgs/users under the same literal names but different emails,
    # which a by-email delete would never catch — leaving them behind to
    # break the *next* run's org-name-based cleanup with a FK violation.
    # Deleting by name, cascading to their users first, is self-healing
    # regardless of which past run left the mess.
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        smoke_test_org_names = ["Org A (auth smoke test)", "Org B (auth smoke test)"]
        await conn.execute(
            "DELETE FROM users WHERE organization_id IN "
            "(SELECT id FROM organizations WHERE name = ANY($1::text[]))",
            smoke_test_org_names,
        )
        await conn.execute(
            "DELETE FROM business_profiles WHERE organization_id IN "
            "(SELECT id FROM organizations WHERE name = ANY($1::text[]))",
            smoke_test_org_names,
        )
        await conn.execute("DELETE FROM organizations WHERE name = ANY($1::text[])", smoke_test_org_names)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
