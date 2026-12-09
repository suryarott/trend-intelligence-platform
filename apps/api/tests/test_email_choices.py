"""Each user chooses which organization emails they get (migration 0111): alert emails and the weekly report, both on by default."""

import uuid

import httpx

from app.auth.session import issue_app_token
from app.db import fresh_worker_session, set_tenant
from app.email import org_notification_recipients


async def _user(admin_conn, org, role="viewer"):
    email = f"{uuid.uuid4().hex[:8]}@test.invalid"
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id", org, role, email)
    return email, {"Authorization": f"Bearer {issue_app_token(uid, org, role)}"}


async def _recipients(org, wants):
    async with fresh_worker_session() as db:
        await set_tenant(db, str(org))
        return set(await org_notification_recipients(db, org, wants))


async def test_each_user_turns_their_own_alert_and_report_emails_on_or_off(admin_conn, make_org, asgi_app):
    org = await make_org()
    (me, my_headers), (other, _) = await _user(admin_conn, org), await _user(admin_conn, org)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/auth/me/emails", headers=my_headers)).json() == {"email_alerts": True, "email_reports": True}
        changed = await client.patch("/auth/me/emails", json={"email_alerts": False}, headers=my_headers)
        assert changed.json() == {"email_alerts": False, "email_reports": True}
    assert await _recipients(org, "email_alerts") == {other}  # only my own choice changed
    assert await _recipients(org, "email_reports") == {me, other}
