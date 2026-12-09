"""Slack and WhatsApp destinations for the weekly brief: editors add and remove Slack channels, each user adds only their own
WhatsApp number with their consent (migration 0112), the target is stored encrypted and only a
masked hint ever comes back, another client cannot see or touch them (RLS), and the weekly job records each channel's outcome
without one failure stopping the rest. Slack and WhatsApp themselves are faked."""

import uuid

import httpx
import pytest
from cryptography.fernet import Fernet

from app import digest_delivery
from app.auth.session import issue_app_token
from app.config import settings
from app.routers import reports as reports_router
from app.slack import SlackDeliveryError
from app.tasks import reports
from app.whatsapp import WhatsAppNotConfiguredError

HOOK = "https://hooks.slack.com/services/T000/B000/abcdWXYZ"


@pytest.fixture(autouse=True)
def keys_and_dns(monkeypatch):
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())

    async def public(_url):
        return None

    monkeypatch.setattr(reports_router, "webhook_url_problem", public)


async def new_user(admin_conn, org, role="client_admin"):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
        org, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return uid, {"Authorization": f"Bearer {issue_app_token(uid, org, role)}"}


async def headers_for(admin_conn, org, role="client_admin"):
    return (await new_user(admin_conn, org, role))[1]


def whatsapp(phone, consent=True):
    return {"kind": "whatsapp", "target": phone, "consent": consent}


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def test_destinations_are_stored_encrypted_and_only_hints_come_back(admin_conn, make_org, asgi_app):
    org = await make_org()
    headers = await headers_for(admin_conn, org)
    async with client(asgi_app) as c:
        slack = await c.post("/reports/destinations", json={"kind": "slack", "target": HOOK}, headers=headers)
        wa = await c.post("/reports/destinations", json=whatsapp("+91 98765 43210"), headers=headers)
        listed = (await c.get("/reports/destinations", headers=headers)).json()
    assert slack.status_code == 201 and slack.json()["hint"] == "hooks.slack.com/…WXYZ"
    assert wa.status_code == 201 and wa.json()["hint"] == "+91 ••••••3210"
    assert [(d["kind"], d["mine"]) for d in listed] == [("slack", False), ("whatsapp", True)] and "B000" not in str(listed)
    stored = await admin_conn.fetch("SELECT target_encrypted FROM digest_destinations WHERE organization_id = $1", org)
    assert all("hooks.slack.com" not in r["target_encrypted"] and "98765" not in r["target_encrypted"] for r in stored)


@pytest.mark.parametrize("kind,target,code,reason", [
    ("slack", "https://example.com/services/x", 422, "hooks.slack.com/services/"),
    ("whatsapp", "98765 43210", 422, "country code"),
    ("email", "a@b.c", 422, None),
])
async def test_a_bad_destination_is_refused_with_the_reason(admin_conn, make_org, asgi_app, kind, target, code, reason):
    headers = await headers_for(admin_conn, await make_org())
    async with client(asgi_app) as c:
        response = await c.post("/reports/destinations", json={"kind": kind, "target": target, "consent": True}, headers=headers)
    assert response.status_code == code
    if reason:
        assert reason in response.json()["detail"]


async def test_the_same_target_twice_and_more_than_the_limit_are_refused(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(reports_router, "MAX_DESTINATIONS_PER_KIND", 2)
    org = await make_org()
    headers, colleague = await headers_for(admin_conn, org), await headers_for(admin_conn, org, "viewer")
    async with client(asgi_app) as c:
        add = lambda hook: c.post("/reports/destinations", json={"kind": "slack", "target": hook}, headers=headers)  # noqa: E731
        assert (await add(HOOK)).status_code == 201
        duplicate = await add(f"  {HOOK} ")  # the same address, typed differently
        assert duplicate.status_code == 409 and "already" in duplicate.json()["detail"]
        assert (await add(HOOK + "2")).status_code == 201
        assert (await add(HOOK + "3")).status_code == 409
        assert (await c.post("/reports/destinations", json=whatsapp("+919876543210"), headers=headers)).status_code == 201
        same_number = await c.post("/reports/destinations", json=whatsapp("+91 98765-43210"), headers=colleague)
        assert same_number.status_code == 409 and "already" in same_number.json()["detail"]


async def test_without_an_encryption_key_nothing_is_saved(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "integration_encryption_key", "")
    org = await make_org()
    headers = await headers_for(admin_conn, org)
    async with client(asgi_app) as c:
        response = await c.post("/reports/destinations", json={"kind": "slack", "target": HOOK}, headers=headers)
    assert response.status_code == 503
    assert await admin_conn.fetchval("SELECT count(*) FROM digest_destinations WHERE organization_id = $1", org) == 0


async def test_a_viewer_cannot_change_destinations_and_another_client_cannot_see_or_delete_them(admin_conn, make_org, asgi_app):
    mine, other = await make_org(), await make_org()
    editor, viewer, stranger = await headers_for(admin_conn, mine), await headers_for(admin_conn, mine, "viewer"), await headers_for(admin_conn, other)
    async with client(asgi_app) as c:
        assert (await c.post("/reports/destinations", json={"kind": "slack", "target": HOOK}, headers=viewer)).status_code == 403
        dest = (await c.post("/reports/destinations", json={"kind": "slack", "target": HOOK}, headers=editor)).json()["id"]
        assert (await c.get("/reports/destinations", headers=stranger)).json() == []
        assert (await c.delete(f"/reports/destinations/{dest}", headers=stranger)).status_code == 404
        assert (await c.post(f"/reports/destinations/{dest}/test", headers=stranger)).status_code == 404
        assert (await c.delete(f"/reports/destinations/{dest}", headers=viewer)).status_code == 403
        assert (await c.delete(f"/reports/destinations/{dest}", headers=editor)).status_code == 204
        assert (await c.get("/reports/destinations", headers=editor)).json() == []


async def test_send_test_delivers_the_current_brief_and_reports_the_outcome(admin_conn, make_org, asgi_app, monkeypatch):
    sent = []

    async def fake_slack(url, text):
        sent.append((url, text))

    monkeypatch.setattr(digest_delivery, "send_slack", fake_slack)
    headers = await headers_for(admin_conn, await make_org())
    async with client(asgi_app) as c:
        dest = (await c.post("/reports/destinations", json={"kind": "slack", "target": HOOK}, headers=headers)).json()["id"]
        outcome = (await c.post(f"/reports/destinations/{dest}/test", headers=headers)).json()
    assert outcome == {"kind": "slack", "hint": "hooks.slack.com/…WXYZ", "status": "sent", "error": None}
    assert sent[0][0] == HOOK and "Nothing to order this week." in sent[0][1] and "/buy-list|Open your Buy List>" in sent[0][1]


async def add_destination(org, kind, target, user_id=None):
    from datetime import datetime, timezone

    from app.crypto import encrypt
    from app.db import fresh_worker_session, set_tenant
    from app.models import DigestDestination

    async with fresh_worker_session() as db:
        await set_tenant(db, str(org))
        db.add(DigestDestination(organization_id=org, kind=kind, target_encrypted=encrypt(target), target_hint=kind, target_fingerprint=uuid.uuid4().hex,
                                 user_id=user_id, opted_in_at=datetime.now(timezone.utc) if user_id else None))
        await db.commit()


async def test_the_weekly_job_records_each_channel_and_one_failure_does_not_stop_the_rest(admin_conn, make_org, monkeypatch):
    org = await make_org()
    owner, _ = await new_user(admin_conn, org, "viewer")
    await add_destination(org, "whatsapp", "+919876543210", owner)
    await add_destination(org, "slack", "https://hooks.slack.com/services/dead")
    await add_destination(org, "slack", HOOK)
    sent = []

    async def fake_slack(url, text):
        if url.endswith("dead"):
            raise SlackDeliveryError("Slack 404: no_service")
        sent.append(url)

    async def no_whatsapp(phone, params):
        raise WhatsAppNotConfiguredError("WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID not configured")

    monkeypatch.setattr(digest_delivery, "send_slack", fake_slack)
    monkeypatch.setattr(digest_delivery, "send_whatsapp", no_whatsapp)
    schedule = await admin_conn.fetchval("INSERT INTO scheduled_reports (organization_id) VALUES ($1) RETURNING id", org)
    report = await reports._generate_and_record(org, schedule)
    assert [(c["kind"], c["status"]) for c in report.channel_status] == [("whatsapp", "failed"), ("slack", "failed"), ("slack", "sent")]
    assert "not configured" in report.channel_status[0]["error"] and "no_service" in report.channel_status[1]["error"]
    assert sent == [HOOK]


async def test_make_one_now_does_not_post_to_chat(admin_conn, make_org, monkeypatch):
    org = await make_org()
    await add_destination(org, "slack", HOOK)

    async def must_not_send(url, text):
        raise AssertionError("on-demand report posted to Slack")

    monkeypatch.setattr(digest_delivery, "send_slack", must_not_send)
    assert (await reports.generate_report_now(org)).channel_status is None


async def test_a_destination_saved_under_another_key_fails_alone(admin_conn, make_org, monkeypatch):
    org = await make_org()
    await add_destination(org, "slack", HOOK)
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())  # the key changed since
    schedule = await admin_conn.fetchval("INSERT INTO scheduled_reports (organization_id) VALUES ($1) RETURNING id", org)
    report = await reports._generate_and_record(org, schedule)
    assert report.channel_status[0]["status"] == "failed" and "decrypted" in report.channel_status[0]["error"]


async def test_send_test_is_limited_because_each_send_posts_or_is_paid(admin_conn, make_org, asgi_app, monkeypatch):
    from app.rate_limit import limiter

    async def fake_slack(url, text):
        return None

    monkeypatch.setattr(digest_delivery, "send_slack", fake_slack)
    headers = await headers_for(admin_conn, await make_org())
    limiter.reset()
    try:
        async with client(asgi_app) as c:
            dest = (await c.post("/reports/destinations", json={"kind": "slack", "target": HOOK}, headers=headers)).json()["id"]
            codes = [(await c.post(f"/reports/destinations/{dest}/test", headers=headers)).status_code for _ in range(6)]
        assert codes == [200] * 5 + [429]
    finally:
        limiter.reset()


async def test_whatsapp_is_each_users_own_number_added_with_their_consent(admin_conn, make_org, asgi_app):
    org = await make_org()
    (_, viewer), editor = await new_user(admin_conn, org, "viewer"), await headers_for(admin_conn, org)
    async with client(asgi_app) as c:
        no_consent = await c.post("/reports/destinations", json=whatsapp("+919876543210", consent=False), headers=viewer)
        assert no_consent.status_code == 422 and "agree" in no_consent.json()["detail"]
        mine = await c.post("/reports/destinations", json=whatsapp("+919876543210"), headers=viewer)  # any role, for themselves
        assert mine.status_code == 201 and mine.json()["mine"] is True
        second = await c.post("/reports/destinations", json=whatsapp("+919876543211"), headers=viewer)
        assert second.status_code == 409 and "remove that number first" in second.json()["detail"]
        # a colleague, even an admin, neither sees it nor can test or remove it
        assert (await c.get("/reports/destinations", headers=editor)).json() == []
        assert (await c.post(f"/reports/destinations/{mine.json()['id']}/test", headers=editor)).status_code == 404
        assert (await c.delete(f"/reports/destinations/{mine.json()['id']}", headers=editor)).status_code == 404
        assert (await c.delete(f"/reports/destinations/{mine.json()['id']}", headers=viewer)).status_code == 204
    assert await admin_conn.fetchval("SELECT count(*) FROM digest_destinations WHERE organization_id = $1", org) == 0


async def test_the_weekly_brief_is_not_sent_to_the_number_of_someone_who_left(admin_conn, make_org, monkeypatch):
    org = await make_org()
    stays, _ = await new_user(admin_conn, org, "viewer")
    left, _ = await new_user(admin_conn, org, "viewer")
    await add_destination(org, "whatsapp", "+919876543210", stays)
    await add_destination(org, "whatsapp", "+919876543299", left)
    await admin_conn.execute("UPDATE users SET status = 'removed' WHERE id = $1", left)
    phones = []

    async def fake_whatsapp(phone, params):
        phones.append(phone)

    monkeypatch.setattr(digest_delivery, "send_whatsapp", fake_whatsapp)
    schedule = await admin_conn.fetchval("INSERT INTO scheduled_reports (organization_id) VALUES ($1) RETURNING id", org)
    await reports._generate_and_record(org, schedule)
    assert phones == ["+919876543210"]
