"""Slack connector against a mocked Slack Web API — no network, no token."""

import asyncio

import httpx
import pytest

from app.config import settings
from app.connectors import slack as mod

LONG = "trend " * 60


class FakeSlack:
    def __init__(self):
        self.calls = []
        self.sent_history_429 = False
        self.team = "T_OWN"
        self.c2_retry_after = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method = request.url.path.rsplit("/", 1)[1]
        params = dict(request.url.params)
        self.calls.append((method, params, request.headers.get("authorization")))
        if method == "auth.test":
            return httpx.Response(200, json={"ok": True, "team_id": self.team, "team": "Some Workspace"})
        if method == "conversations.list":
            if "cursor" not in params:
                return httpx.Response(200, json={"ok": True, "channels": [
                    {"id": "C1", "name": "trend-watch", "is_member": True},
                    {"id": "C9", "name": "random", "is_member": False},
                ], "response_metadata": {"next_cursor": "page2"}})
            return httpx.Response(200, json={"ok": True, "channels": [{"id": "C2", "name": "secret-proj", "is_member": True}],
                                             "response_metadata": {"next_cursor": ""}})
        if method == "conversations.history":
            if params["channel"] == "C2":
                if self.c2_retry_after is not None:
                    return httpx.Response(429, headers={"Retry-After": str(self.c2_retry_after)})
                return httpx.Response(200, json={"ok": False, "error": "not_in_channel"})
            if not self.sent_history_429:
                self.sent_history_429 = True
                return httpx.Response(429, headers={"Retry-After": "0"})
            if "cursor" not in params:
                return httpx.Response(200, json={"ok": True, "has_more": True, "response_metadata": {"next_cursor": "h2"}, "messages": [
                    {"ts": "1.1", "text": "<@U123> saw <https://shop.example/x|recovery sandals> blowing up in <#C77|sneakers> &amp; stores",
                     "user": "U999", "reply_count": 4, "reactions": [{"name": "fire", "count": 3}, {"name": "eyes", "count": 2}]},
                    {"ts": "1.2", "text": "deploy done", "bot_id": "B1", "subtype": "bot_message"},
                    {"ts": "1.3", "text": "<@U5> has joined the channel", "subtype": "channel_join"},
                    {"ts": "1.4", "text": "", "user": "U1"},
                ]})
            return httpx.Response(200, json={"ok": True, "has_more": False, "messages": [
                {"ts": "1.5", "text": LONG, "user": "U2", "subtype": "thread_broadcast"},
            ]})
        raise AssertionError(f"unexpected method {method}")


@pytest.fixture
def fake(monkeypatch):
    api = FakeSlack()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(mod.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(api), **kw))
    monkeypatch.setattr(settings, "slack_connector_enabled", True)
    monkeypatch.setattr(settings, "slack_bot_token", "xoxb-test")
    monkeypatch.setattr(settings, "slack_team_id", "T_OWN")
    return api


@pytest.mark.parametrize("enabled,token,team", [(False, "", ""), (True, "xoxb-t", "")])
def test_config_refusals(monkeypatch, enabled, token, team):
    monkeypatch.setattr(settings, "slack_connector_enabled", enabled)
    monkeypatch.setattr(settings, "slack_bot_token", token)
    monkeypatch.setattr(settings, "slack_team_id", team)
    with pytest.raises(RuntimeError):
        mod.SlackConnector()


def test_happy_path(fake):
    signals, failed = asyncio.run(mod.SlackConnector().fetch_signals())
    assert all(auth == "Bearer xoxb-test" for _, _, auth in fake.calls)
    assert {p["channel"] for m, p, _ in fake.calls if m == "conversations.history"} == {"C1", "C2"}  # C9 never read
    assert len(signals) == 2
    first, second = signals
    assert {k: first[k] for k in ("source", "external_id", "raw_text", "engagement")} == {
        "source": "slack", "external_id": "slack-C1-1.1",
        "raw_text": "Slack #trend-watch: @someone saw recovery sandals blowing up in #sneakers & stores",
        "engagement": 9,
    }
    # Evidence (migration 0037): posting time from ts, channel as the query, no URL.
    assert first["published_at"].timestamp() == 1.1 and first["query"] == "#trend-watch"
    assert "url" not in first
    assert "U999" not in str(signals) and "U123" not in str(signals)
    assert second["external_id"] == "slack-C1-1.5" and second["raw_text"].endswith("…")
    assert len(second["raw_text"]) <= len("Slack #trend-watch: ") + 200
    assert failed == ["#secret-proj: conversations.history: not_in_channel"]


def test_oversized_retry_after_fails_one_channel(fake):
    fake.c2_retry_after = 999
    fake.sent_history_429 = True
    signals, failed = asyncio.run(mod.SlackConnector().fetch_signals())
    assert len(signals) == 2 and len(failed) == 1 and "exceeds 120s" in failed[0]


def test_foreign_workspace_refused_before_reading(fake):
    fake.team = "T_SOMEONE_ELSE"
    signals, failed = asyncio.run(mod.SlackConnector().fetch_signals())
    assert signals == [] and "refusing" in failed[0]
    assert [m for m, _, _ in fake.calls] == ["auth.test"]
