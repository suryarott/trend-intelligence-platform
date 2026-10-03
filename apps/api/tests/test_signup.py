"""POST /auth/signup when the email already belongs to another sign-in: a
clear 409 (it used to be an unhandled unique-violation 500, which the
browser reports as a CORS error), and no empty organisation left behind."""

import uuid

import httpx

from app.auth.identity import VerifiedIdentity
from app.main import app
from app.routers import auth as auth_router


async def test_signup_with_an_email_owned_by_another_sign_in_is_a_409_and_leaves_no_org(admin_conn, monkeypatch):
    tag = uuid.uuid4().hex[:8]
    email, org_names = f"owner-{tag}@example.com", [f"First {tag}", f"Second {tag}"]
    identities = {"a": f"clerk_a_{tag}", "b": f"clerk_b_{tag}"}

    async def fake_identity(credentials):
        return VerifiedIdentity(external_auth_id=identities[credentials.credentials], email=None, provider="clerk")

    monkeypatch.setattr(auth_router, "_resolve_identity", fake_identity)

    async def signup(who: str, org_name: str):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            return await client.post("/auth/signup", headers={"Authorization": f"Bearer {who}"},
                                     json={"organization_name": org_name, "email": email})

    try:
        assert (await signup("a", org_names[0])).status_code == 200
        again = await signup("a", org_names[0])  # same sign-in twice: the existing "sign in instead" 409
        assert again.status_code == 409 and "sign in instead" in again.json()["detail"]
        clash = await signup("b", org_names[1])  # a different sign-in claiming the same email
        assert clash.status_code == 409 and "already registered" in clash.json()["detail"]
        assert await admin_conn.fetchval("SELECT count(*) FROM organizations WHERE name = $1", org_names[1]) == 0
    finally:
        org_ids = [r["id"] for r in await admin_conn.fetch("SELECT id FROM organizations WHERE name = ANY($1)", org_names)]
        await admin_conn.execute("DELETE FROM users WHERE organization_id = ANY($1)", org_ids)
        await admin_conn.execute("DELETE FROM business_profiles WHERE organization_id = ANY($1)", org_ids)
        await admin_conn.execute("DELETE FROM organizations WHERE id = ANY($1)", org_ids)
