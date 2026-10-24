"""Team invites (migration 0083): a client admin invites a colleague, who signs up through the link and lands in the same
organisation with the invited role. The link works once, can be revoked, expires, is never stored (only its hash), and one
organisation cannot see or revoke another's invites. Only admins invite."""

import uuid
from urllib.parse import parse_qs, urlsplit

import httpx

from app.auth.identity import VerifiedIdentity
from app.auth.session import issue_app_token
from app.routers import auth as auth_router
from app.routers import team


async def _user(admin_conn, org_id, role="client_admin"):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email, external_auth_id) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3, $4) RETURNING id",
        org_id, role, f"{uuid.uuid4().hex[:8]}@example.com", f"clerk_{uuid.uuid4().hex[:8]}")
    return uid, issue_app_token(uid, org_id, role)


def _client(asgi_app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test")


async def _join(asgi_app, monkeypatch, token, email):
    sub = f"clerk_new_{uuid.uuid4().hex[:8]}"

    async def fake_identity(credentials):
        return VerifiedIdentity(external_auth_id=sub, email=None, provider="clerk")

    monkeypatch.setattr(auth_router, "_resolve_identity", fake_identity)
    async with _client(asgi_app) as c:
        return await c.post("/auth/signup", headers={"Authorization": "Bearer x"}, json={"invite_token": token, "email": email})


async def _cleanup(admin_conn, org_ids):
    await admin_conn.execute("DELETE FROM organization_invites WHERE organization_id = ANY($1)", org_ids)
    await admin_conn.execute("DELETE FROM users WHERE organization_id = ANY($1)", org_ids)


async def test_an_invited_colleague_joins_the_same_organisation_with_the_invited_role_once(admin_conn, make_org, monkeypatch, asgi_app):
    org = await make_org()
    _, admin_token = await _user(admin_conn, org)
    email = f"colleague-{uuid.uuid4().hex[:6]}@example.com"
    try:
        async with _client(asgi_app) as c:
            made = await c.post("/team/invites", headers={"Authorization": f"Bearer {admin_token}"}, json={"email": email.upper(), "role": "viewer"})
            assert made.status_code == 201 and made.json()["email"] == email and made.json()["emailed"] is False  # no email set up in tests
            raw = parse_qs(urlsplit(made.json()["link"]).query)["invite"][0]
            stored = await admin_conn.fetchval("SELECT token_hash FROM organization_invites WHERE email = $1", email)
            assert stored == team.token_hash(raw) and raw not in stored  # only the hash is kept
            listed = (await c.get("/team", headers={"Authorization": f"Bearer {admin_token}"})).json()
            assert [i["email"] for i in listed["invites"]] == [email]

        joined = await _join(asgi_app, monkeypatch, raw, email)
        assert joined.status_code == 200 and joined.json()["organization_id"] == str(org) and joined.json()["role"] == "viewer"
        assert await admin_conn.fetchval("SELECT count(*) FROM organizations WHERE id = $1", org) == 1
        assert await admin_conn.fetchval("SELECT accepted_at IS NOT NULL FROM organization_invites WHERE email = $1", email)

        again = await _join(asgi_app, monkeypatch, raw, f"other-{uuid.uuid4().hex[:6]}@example.com")
        assert again.status_code == 400 and "no longer valid" in again.json()["detail"]
        async with _client(asgi_app) as c:
            team_now = (await c.get("/team", headers={"Authorization": f"Bearer {admin_token}"})).json()
        assert email in [m["email"] for m in team_now["members"]] and team_now["invites"] == []
    finally:
        await _cleanup(admin_conn, [org])


async def test_revoked_expired_or_forged_links_do_not_open(admin_conn, make_org, monkeypatch, asgi_app):
    org = await make_org()
    _, admin_token = await _user(admin_conn, org)
    try:
        async with _client(asgi_app) as c:
            first = (await c.post("/team/invites", headers={"Authorization": f"Bearer {admin_token}"}, json={"email": "a@example.com"})).json()
            second = (await c.post("/team/invites", headers={"Authorization": f"Bearer {admin_token}"}, json={"email": "b@example.com"})).json()
            assert (await c.delete(f"/team/invites/{first['id']}", headers={"Authorization": f"Bearer {admin_token}"})).status_code == 204
        await admin_conn.execute("UPDATE organization_invites SET expires_at = now() - interval '1 minute' WHERE id = $1", uuid.UUID(second["id"]))
        for link in (first["link"], second["link"]):
            raw = parse_qs(urlsplit(link).query)["invite"][0]
            assert (await _join(asgi_app, monkeypatch, raw, f"x-{uuid.uuid4().hex[:6]}@example.com")).status_code == 400
        assert (await _join(asgi_app, monkeypatch, "made-up-token", "y@example.com")).status_code == 400
    finally:
        await _cleanup(admin_conn, [org])


async def test_only_admins_invite_and_one_organisation_cannot_touch_anothers_invites(admin_conn, make_org, asgi_app):
    mine, theirs = await make_org(), await make_org()
    _, my_admin = await _user(admin_conn, mine)
    _, my_viewer = await _user(admin_conn, mine, role="viewer")
    _, their_admin = await _user(admin_conn, theirs)
    try:
        async with _client(asgi_app) as c:
            assert (await c.post("/team/invites", headers={"Authorization": f"Bearer {my_viewer}"}, json={"email": "v@example.com"})).status_code == 403
            theirs_invite = (await c.post("/team/invites", headers={"Authorization": f"Bearer {their_admin}"}, json={"email": "t@example.com"})).json()
            assert (await c.delete(f"/team/invites/{theirs_invite['id']}", headers={"Authorization": f"Bearer {my_admin}"})).status_code == 404
            assert (await c.get("/team", headers={"Authorization": f"Bearer {my_admin}"})).json()["invites"] == []
            member_email = await admin_conn.fetchval("SELECT email FROM users WHERE organization_id = $1 LIMIT 1", mine)
            dup = await c.post("/team/invites", headers={"Authorization": f"Bearer {my_admin}"}, json={"email": member_email})
            assert dup.status_code == 409
    finally:
        await _cleanup(admin_conn, [mine, theirs])


async def test_a_new_organisation_still_needs_a_name(monkeypatch, asgi_app):
    async def fake_identity(credentials):
        return VerifiedIdentity(external_auth_id=f"clerk_{uuid.uuid4().hex[:8]}", email=None, provider="clerk")

    monkeypatch.setattr(auth_router, "_resolve_identity", fake_identity)
    async with _client(asgi_app) as c:
        response = await c.post("/auth/signup", headers={"Authorization": "Bearer x"}, json={"organization_name": "  "})
    assert response.status_code == 422
