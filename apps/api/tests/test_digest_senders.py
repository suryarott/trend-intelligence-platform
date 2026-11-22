"""Slack and WhatsApp senders for the weekly brief: only a real Slack webhook is accepted, WhatsApp needs its keys and an
international number, the request is what each API expects, and every refusal raises with the reason. HTTP is mocked."""

import json

import httpx
import pytest

from app import slack, whatsapp
from app.config import settings

HOOK = "https://hooks.slack.com/services/T000/B000/abcdWXYZ"


def capture(monkeypatch, module, status=200, body="ok"):
    """Route the module's httpx calls to a fake server; returns the list the requests land in."""
    seen: list[httpx.Request] = []
    real = httpx.AsyncClient

    def handler(request):
        seen.append(request)
        return httpx.Response(status, text=body)

    monkeypatch.setattr(module.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return seen


@pytest.fixture
def public_dns(monkeypatch):
    async def fine(_url):
        return None

    monkeypatch.setattr(slack, "webhook_url_problem", fine)


@pytest.mark.parametrize("url", [
    "http://hooks.slack.com/services/x",
    "https://hooks.slack.com.evil.example/services/x",
    "https://example.com/services/x",
    "https://hooks.slack.com/workflows/x",
    "",
])
def test_only_a_slack_incoming_webhook_address_is_accepted(url):
    assert "hooks.slack.com/services/" in slack.slack_url_problem(url)


def test_the_slack_hint_never_shows_the_secret_part():
    assert slack.slack_hint(HOOK) == "hooks.slack.com/…WXYZ" and "B000" not in slack.slack_hint(HOOK)


async def test_slack_gets_the_text_as_json(monkeypatch, public_dns):
    seen = capture(monkeypatch, slack)
    await slack.send_slack(HOOK, "*hi*")
    assert str(seen[0].url) == HOOK and json.loads(seen[0].content) == {"text": "*hi*"}


async def test_a_deleted_slack_webhook_raises_with_slacks_reason(monkeypatch, public_dns):
    capture(monkeypatch, slack, status=404, body="no_service")
    with pytest.raises(slack.SlackDeliveryError, match="404: no_service"):
        await slack.send_slack(HOOK, "hi")


async def test_slack_refuses_a_non_slack_address_and_an_empty_message_without_sending(monkeypatch, public_dns):
    seen = capture(monkeypatch, slack)
    with pytest.raises(slack.SlackDeliveryError):
        await slack.send_slack("https://example.com/services/x", "hi")
    with pytest.raises(slack.SlackDeliveryError, match="empty"):
        await slack.send_slack(HOOK, "  ")
    assert seen == []


async def test_slack_runs_the_private_network_check_before_sending(monkeypatch):
    async def inside(_url):
        return "That address points inside a private network, which webhooks cannot use."

    monkeypatch.setattr(slack, "webhook_url_problem", inside)
    seen = capture(monkeypatch, slack)
    with pytest.raises(slack.SlackDeliveryError, match="private network"):
        await slack.send_slack(HOOK, "hi")
    assert seen == []


@pytest.mark.parametrize("raw,phone", [("+91 98765 43210", "+919876543210"), ("+1 (415) 555-0100", "+14155550100")])
def test_phone_numbers_are_normalised(raw, phone):
    assert whatsapp.normalize_phone(raw) == phone


@pytest.mark.parametrize("raw", ["9876543210", "+0123456789", "+91 98", "call me", ""])
def test_a_number_without_its_country_code_is_refused(raw):
    with pytest.raises(ValueError, match="country code"):
        whatsapp.normalize_phone(raw)


def test_the_phone_hint_shows_country_code_and_last_four():
    assert whatsapp.phone_hint("+919876543210") == "+91 ••••••3210"


@pytest.fixture
def wa_keys(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_access_token", "tok")
    monkeypatch.setattr(settings, "whatsapp_phone_number_id", "12345")


async def test_whatsapp_without_keys_raises_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "whatsapp_access_token", "")
    seen = capture(monkeypatch, whatsapp)
    with pytest.raises(whatsapp.WhatsAppNotConfiguredError):
        await whatsapp.send_whatsapp("+919876543210", ["1"])
    assert seen == []


async def test_whatsapp_sends_the_approved_template_with_its_parameters(monkeypatch, wa_keys):
    seen = capture(monkeypatch, whatsapp, body="{}")
    await whatsapp.send_whatsapp("+91 98765 43210", ["2", "₹500.00", "Mat (order 3 now)", "1", "https://x/buy-list"])
    req = seen[0]
    assert str(req.url) == "https://graph.facebook.com/v23.0/12345/messages"
    assert req.headers["Authorization"] == "Bearer tok"
    body = json.loads(req.content)
    assert body["to"] == "919876543210" and body["type"] == "template"
    assert body["template"]["name"] == "weekly_buy_brief" and body["template"]["language"] == {"code": "en"}
    assert [p["text"] for p in body["template"]["components"][0]["parameters"]][1] == "₹500.00"


async def test_whatsapp_refusals_raise_with_metas_reason_and_empty_parameters_never_go_out(monkeypatch, wa_keys):
    seen = capture(monkeypatch, whatsapp, status=400, body='{"error":{"message":"Template name does not exist"}}')
    with pytest.raises(whatsapp.WhatsAppDeliveryError, match="needs text"):
        await whatsapp.send_whatsapp("+919876543210", ["1", ""])
    assert seen == []
    with pytest.raises(whatsapp.WhatsAppDeliveryError, match="Template name does not exist"):
        await whatsapp.send_whatsapp("+919876543210", ["1"])
