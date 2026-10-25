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
    await admin_conn.execute("DELETE FROM audit_logs WHERE organization_id = ANY($1)", org_ids)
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


# --- members: remove, restore, change role (2026-10-25) ----------------------------------------------------------------------------


def _h(token):
    return {"Authorization": f"Bearer {token}"}


async def test_an_admin_changes_a_role_and_it_applies_at_the_members_next_request_and_is_audited(admin_conn, make_org, asgi_app):
    org = await make_org()
    admin_id, admin = await _user(admin_conn, org)
    viewer_id, viewer = await _user(admin_conn, org, role="viewer")
    try:
        async with _client(asgi_app) as c:
            assert (await c.post("/team/invites", headers=_h(viewer), json={"email": "x@example.com"})).status_code == 403
            members = {m["id"]: m for m in (await c.get("/team", headers=_h(admin))).json()["members"]}
            assert members[str(admin_id)]["you"] is True and members[str(viewer_id)]["you"] is False
            changed = await c.patch(f"/team/members/{viewer_id}", headers=_h(admin), json={"role": "client_admin"})
            assert changed.status_code == 200 and changed.json()["role"] == "client_admin"
            # the same session token (it still says "viewer") now acts with the new role
            assert (await c.post("/team/invites", headers=_h(viewer), json={"email": "x@example.com"})).status_code == 201
            assert (await c.patch(f"/team/members/{viewer_id}", headers=_h(admin), json={"role": "owner"})).status_code == 422
        logged = await admin_conn.fetchrow("SELECT action, actor_user_id, details_json::text AS d FROM audit_logs WHERE entity_id = $1", viewer_id)
        assert logged["action"] == "team.member.role" and logged["actor_user_id"] == admin_id and '"to": "client_admin"' in logged["d"]
    finally:
        await _cleanup(admin_conn, [org])


async def test_a_removed_member_is_signed_out_at_once_cannot_sign_in_and_can_be_restored(admin_conn, make_org, asgi_app, monkeypatch):
    org = await make_org()
    _, admin = await _user(admin_conn, org)
    member_id, member = await _user(admin_conn, org, role="client_manager")
    sub = await admin_conn.fetchval("SELECT external_auth_id FROM users WHERE id = $1", member_id)
    email = await admin_conn.fetchval("SELECT email FROM users WHERE id = $1", member_id)

    async def fake_identity(credentials):
        return VerifiedIdentity(external_auth_id=sub, email=None, provider="clerk")

    monkeypatch.setattr(auth_router, "_resolve_identity", fake_identity)
    try:
        async with _client(asgi_app) as c:
            assert (await c.get("/team", headers=_h(member))).status_code == 200
            removed = await c.delete(f"/team/members/{member_id}", headers=_h(admin))
            assert removed.status_code == 200 and removed.json()["status"] == "removed"
            refused = await c.get("/team", headers=_h(member))
            assert refused.status_code == 403 and refused.json()["detail"].startswith("This account was removed")
            assert (await c.post("/auth/login", headers={"Authorization": "Bearer x"})).status_code == 403
            listed = {m["email"]: m["status"] for m in (await c.get("/team", headers=_h(admin))).json()["members"]}
            assert listed[email] == "removed"  # kept, so what they did keeps its author
            again = await c.post("/team/invites", headers=_h(admin), json={"email": email})
            assert again.status_code == 409 and "restore" in again.json()["detail"]
            assert (await c.patch(f"/team/members/{member_id}", headers=_h(admin), json={"role": "viewer"})).status_code == 409
            assert (await c.post(f"/team/members/{member_id}/restore", headers=_h(admin))).json()["status"] == "active"
            assert (await c.get("/team", headers=_h(member))).status_code == 200
        actions = [r["action"] for r in await admin_conn.fetch("SELECT action FROM audit_logs WHERE entity_id = $1 ORDER BY created_at", member_id)]
        assert actions == ["team.member.remove", "team.member.restore"]
    finally:
        await _cleanup(admin_conn, [org])


async def test_no_admin_changes_their_own_access_and_a_demoted_or_removed_admin_loses_admin_rights_at_once(admin_conn, make_org, asgi_app):
    org = await make_org()
    first_id, first = await _user(admin_conn, org)
    second_id, second = await _user(admin_conn, org)
    try:
        async with _client(asgi_app) as c:
            assert (await c.delete(f"/team/members/{first_id}", headers=_h(first))).status_code == 409  # never oneself
            assert (await c.patch(f"/team/members/{first_id}", headers=_h(first), json={"role": "viewer"})).status_code == 409
            assert (await c.patch(f"/team/members/{second_id}", headers=_h(first), json={"role": "viewer"})).status_code == 200
            # `second` is no longer an admin, so it cannot act as one any more (the role is read on each request)
            assert (await c.delete(f"/team/members/{first_id}", headers=_h(second))).status_code == 403
            await admin_conn.execute("UPDATE users SET role_id = (SELECT id FROM roles WHERE name = 'client_admin') WHERE id = $1", second_id)
            await admin_conn.execute("UPDATE users SET status = 'removed' WHERE id = $1", second_id)  # an admin, but removed: not counted
            third_id, third = await _user(admin_conn, org)
            assert (await c.delete(f"/team/members/{first_id}", headers=_h(third))).status_code == 200  # third remains
            last = await c.patch(f"/team/members/{third_id}", headers=_h(first), json={"role": "viewer"})
            assert last.status_code == 403  # first was removed: their session no longer works
            assert (await c.delete(f"/team/members/{second_id}", headers=_h(third))).status_code == 200  # already removed: no change
    finally:
        await _cleanup(admin_conn, [org])


async def test_one_organisation_cannot_see_or_change_anothers_members(admin_conn, make_org, asgi_app):
    mine, theirs = await make_org(), await make_org()
    _, my_admin = await _user(admin_conn, mine)
    their_member, _ = await _user(admin_conn, theirs, role="viewer")
    try:
        async with _client(asgi_app) as c:
            assert (await c.delete(f"/team/members/{their_member}", headers=_h(my_admin))).status_code == 404
            assert (await c.patch(f"/team/members/{their_member}", headers=_h(my_admin), json={"role": "client_admin"})).status_code == 404
        assert await admin_conn.fetchval("SELECT status FROM users WHERE id = $1", their_member) == "active"
    finally:
        await _cleanup(admin_conn, [mine, theirs])
