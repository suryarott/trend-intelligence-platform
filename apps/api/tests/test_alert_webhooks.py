"""Alert-rule webhooks cannot be aimed at the server's own network: refused when the rule is saved (with a reason the client can
act on) and again just before sending (app/webhook_safety.py). IP literals are used so no real DNS lookup is needed."""

import json
import types
import uuid

import httpx
import pytest

from app.auth.session import issue_app_token
from app.config import settings
from app.tasks import alerts as alert_task

PUBLIC = "https://93.184.216.34/hook"


@pytest.fixture
async def editor(admin_conn, make_org):
    org = await make_org()
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_admin'), $2) RETURNING id", org, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return org, {"Authorization": f"Bearer {issue_app_token(uid, org, 'client_admin')}"}


def rule(url, channel="webhook"):
    return {"name": "r", "rule_json": {"metric": "demand_event"}, "channel": channel, "webhook_url": url}


@pytest.mark.parametrize("url,reason", [
    ("http://93.184.216.34/hook", "https://"),
    ("https://127.0.0.1/hook", "private network"),
    ("https://169.254.169.254/latest/meta-data", "private network"),
    ("https://10.0.0.5/hook", "private network"),
    ("https://[::1]/hook", "private network"),
    ("https://93.184.216.34:5432/hook", "standard https port"),
])
async def test_a_rule_with_an_unsafe_webhook_address_is_refused_with_the_reason(editor, asgi_app, url, reason):
    _, headers = editor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        response = await client.post("/alerts", json=rule(url), headers=headers)
    assert response.status_code == 422 and reason in response.json()["detail"]


async def test_a_public_https_webhook_and_an_email_rule_are_accepted(editor, asgi_app):
    _, headers = editor
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.post("/alerts", json=rule(PUBLIC), headers=headers)).status_code == 201
        assert (await client.post("/alerts", json=rule(None, channel="email"), headers=headers)).status_code == 201
        # an address is irrelevant to an email rule, so it is not checked
        assert (await client.post("/alerts", json=rule("https://127.0.0.1/ignored", channel="email"), headers=headers)).status_code == 201


async def test_editing_a_rule_cannot_move_its_webhook_inside_but_pausing_a_rule_is_always_allowed(editor, asgi_app, admin_conn):
    org, headers = editor
    good = await admin_conn.fetchval(
        "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url, active) VALUES ($1, 'good', $2::jsonb, 'webhook', $3, true) RETURNING id", org, json.dumps({"metric": "demand_event"}), PUBLIC)
    stored_bad = await admin_conn.fetchval(
        "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url, active) VALUES ($1, 'old', $2::jsonb, 'webhook', 'http://localhost:6379/', true) RETURNING id", org, json.dumps({"metric": "demand_event"}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.put(f"/alerts/{good}", json={"webhook_url": "https://127.0.0.1/x"}, headers=headers)).status_code == 422
        assert (await client.put(f"/alerts/{good}", json={"channel": "email"}, headers=headers)).status_code == 200  # no address needed any more
        assert (await client.put(f"/alerts/{stored_bad}", json={"active": False}, headers=headers)).status_code == 200  # an old bad rule can still be paused
        assert (await client.put(f"/alerts/{stored_bad}", json={"channel": "webhook"}, headers=headers)).status_code == 422  # but not re-saved as a webhook


async def test_nothing_is_sent_to_an_unsafe_address_even_if_a_rule_with_one_was_saved_before(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("a request was made to an unsafe address")

    monkeypatch.setattr(alert_task.httpx, "AsyncClient", forbidden)
    old_rule = types.SimpleNamespace(channel="webhook", webhook_url="https://10.1.2.3/hook", organization_id=uuid.uuid4(), name="old")
    status, note = await alert_task._attempt_channel_delivery(None, old_rule, "hello")
    assert status == "failed" and "not allowed" in note and "private network" in note


async def test_an_alert_email_says_what_happened_links_to_it_and_names_the_rule(monkeypatch):
    sent = []

    async def recipients(db, org, wants):
        return ["a@test.invalid", "b@test.invalid"]

    async def send(to, subject, html):
        sent.append((to, subject, html))

    monkeypatch.setattr(alert_task, "org_notification_recipients", recipients)
    monkeypatch.setattr(alert_task, "send_email", send)
    monkeypatch.setattr(settings, "web_app_url", "https://app.example.test")
    price_rule = types.SimpleNamespace(channel="email", webhook_url=None, organization_id=uuid.uuid4(), name="Undercut <5%",
                                       rule_json={"metric": "price_event"})
    assert (await alert_task._attempt_channel_delivery(None, price_rule, "Mug: a seller undercuts you by 12%"))[0] == "sent"
    to, subject, body = sent[-1]
    assert to == ["a@test.invalid", "b@test.invalid"] and subject == "Nexsys alert: Mug: a seller undercuts you by 12%"
    assert 'href="https://app.example.test/pricing"' in body and 'href="https://app.example.test/alerts"' in body
    assert "Undercut &lt;5%" in body and "<5%" not in body  # the client's own words are escaped

    opportunity_rule = types.SimpleNamespace(**{**vars(price_rule), "rule_json": {"metric": "opportunity"}})
    await alert_task._attempt_channel_delivery(None, opportunity_rule, "x" * 200, "/opportunities/42")
    assert 'href="https://app.example.test/opportunities/42"' in sent[-1][2] and len(sent[-1][1]) == len("Nexsys alert: ") + 110


async def test_a_slack_rule_needs_a_slack_address_and_never_shows_it_whole(editor, asgi_app, admin_conn):
    org, headers = editor
    secret = "https://hooks.slack.com/services/T000/B000/abcdefSECRET"
    await admin_conn.execute(
        "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url) VALUES ($1, 's', '{}'::jsonb, 'slack', $2)", org, secret)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        refused = await client.post("/alerts", json=rule(PUBLIC, channel="slack"), headers=headers)
        assert refused.status_code == 422 and "hooks.slack.com" in refused.json()["detail"]
        assert (await client.post("/alerts", json=rule(None, channel="slack"), headers=headers)).status_code == 422
        (listed,) = [r for r in (await client.get("/alerts", headers=headers)).json() if r["channel"] == "slack"]
    assert listed["webhook_url"] == "hooks.slack.com/…CRET"


async def test_a_slack_alert_is_sent_as_slack_text_with_a_link(monkeypatch):
    posted = []

    async def send(url, text):
        posted.append((url, text))

    monkeypatch.setattr(alert_task, "send_slack", send)
    monkeypatch.setattr(settings, "web_app_url", "https://app.example.test")
    slack_rule = types.SimpleNamespace(channel="slack", webhook_url="https://hooks.slack.com/services/x", organization_id=uuid.uuid4(),
                                       name="r", rule_json={"metric": "rank_event"})
    assert (await alert_task._attempt_channel_delivery(None, slack_rule, "Mug <rank 3> & up"))[0] == "sent"
    assert posted == [("https://hooks.slack.com/services/x", "*Nexsys alert:* Mug &lt;rank 3&gt; &amp; up\n<https://app.example.test/rank-tracker|Open in Nexsys>")]

    async def refuse(url, text):
        raise alert_task.SlackDeliveryError("Slack 404: no_service")

    monkeypatch.setattr(alert_task, "send_slack", refuse)
    status, note = await alert_task._attempt_channel_delivery(None, slack_rule, "x")
    assert status == "failed" and "no_service" in note
