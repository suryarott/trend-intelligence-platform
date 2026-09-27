"""Slack source adapter — the official Slack Web API (read-only bot token),
for the OPERATOR'S OWN workspace only. Tier 3 (first-party/curated, per
docs/DATA_ACQUISITION_TIERS.md) via a Tier 1 mechanism: a live version of
the seed list, where the operator's own team posts trend observations
into channels the bot has been invited to.

Why own-workspace only, enforced rather than just documented: Slack's API
Terms of Service (slack.com/terms-of-service/api, checked 2026-09-26)
forbid, for apps reading *other organizations'* workspaces, "persistent
copies, archives, indexes, or long-term data stores" of their data,
"background data collection or scraping for data unrelated to user
queries," and using "data collected from one organization to directly
benefit a different organization" — all three of which describe exactly
what this pipeline does (staged_raw_signals are kept, collected on a
schedule, and feed platform-wide trends every client sees). Reading a
client's or a community's workspace would breach those terms, so
fetch_signals() refuses unless the token's own workspace (auth.test's
team_id) matches the explicitly configured slack_team_id.

An app created in and installed only to its own workspace is what Slack
calls an internal customer-built app — exempt from the 2025 throttle on
non-Marketplace apps (conversations.history cut to 1 request/minute, 15
messages/request). Retry-After handling below still copes if an install
does end up throttled, just slowly.

Top-level messages only: thread replies need conversations.replies, a
second throttled method, for signal that's mostly already reflected in
the parent's reply_count (counted as engagement here). Author identity is
never stored — only a ~200-char snippet of the text, the channel name,
and engagement counts (doc rules 2/5).

Not yet live-tested — no Slack workspace/bot token exists in this
environment. Endpoints, scopes, arguments and response fields follow
Slack's own method reference (conversations.list, conversations.history,
auth.test); the first real run is the actual verification.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timezone

import httpx

from app.config import settings

API_BASE = "https://slack.com/api"
SOURCE_NAME = "slack"
SNIPPET_CHARS = 200
# Beyond this, a 429's Retry-After means the install is throttled hard
# enough that waiting it out inside one task run isn't worthwhile —
# surfaced as that channel's failure instead.
MAX_RETRY_AFTER_SECONDS = 120
MAX_ATTEMPTS = 3
# Human top-level posts only — joins, topic changes and bot posts aren't signal.
_KEEP_SUBTYPES = {None, "thread_broadcast"}

_USER_MENTION = re.compile(r"<@[A-Z0-9]+(?:\|[^>]*)?>")
_CHANNEL_REF = re.compile(r"<#[A-Z0-9]+\|([^>]*)>")
_LINK = re.compile(r"<(https?://[^|>]+)(?:\|([^>]*))?>")
_SPECIAL = re.compile(r"<!(\w+)(?:\|[^>]*)?>")


def _clean(text: str) -> str:
    """Slack mrkdwn -> plain text: user mentions anonymized (never stored),
    channel refs and links reduced to their readable label."""
    text = _USER_MENTION.sub("@someone", text)
    text = _CHANNEL_REF.sub(lambda m: f"#{m.group(1)}", text)
    text = _LINK.sub(lambda m: m.group(2) or m.group(1), text)
    text = _SPECIAL.sub(lambda m: f"@{m.group(1)}", text)
    text = text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    return " ".join(text.split())


def _snippet(text: str) -> str:
    return text if len(text) <= SNIPPET_CHARS else text[: SNIPPET_CHARS - 1].rstrip() + "…"


class SlackApiError(Exception):
    pass


class SlackConnector:
    def __init__(self) -> None:
        if not settings.slack_connector_enabled:
            raise RuntimeError("Slack connector is disabled (slack_connector_enabled=False) — an operator decision, not a bug.")
        if not settings.slack_bot_token or not settings.slack_team_id:
            raise RuntimeError(
                "slack_connector_enabled=True but slack_bot_token and/or slack_team_id is not set — see the "
                "ingestion-engine README's 'Slack setup' for creating the app in your own workspace."
            )

    async def fetch_signals(self) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals rows, failures). One channel's
        failure never affects another's."""
        headers = {"Authorization": f"Bearer {settings.slack_bot_token}"}
        async with httpx.AsyncClient(timeout=30.0, headers=headers) as client:
            try:
                identity = await self._call(client, "auth.test", {})
            except Exception as exc:  # noqa: BLE001 — nothing else can run without a valid identity
                return [], [f"auth.test failed: {exc}"]
            if identity.get("team_id") != settings.slack_team_id:
                return [], [
                    f"token belongs to workspace {identity.get('team_id')} ({identity.get('team')}), not the configured "
                    f"slack_team_id {settings.slack_team_id} — refusing: Slack's API terms forbid storing another "
                    "organization's data (see slack.py's module docstring)"
                ]

            try:
                channels = await self._member_channels(client)
            except Exception as exc:  # noqa: BLE001
                return [], [f"conversations.list failed: {exc}"]

            oldest = f"{time.time() - settings.slack_lookback_hours * 3600:.6f}"
            signals: list[dict] = []
            failed: list[str] = []
            for channel in channels:
                try:
                    signals.extend(await self._channel_signals(client, channel, oldest))
                except Exception as exc:  # noqa: BLE001 — one channel's failure isolated
                    failed.append(f"#{channel.get('name', channel['id'])}: {exc}")
        return signals, failed

    async def _call(self, client: httpx.AsyncClient, method: str, params: dict) -> dict:
        for _ in range(MAX_ATTEMPTS):
            response = await client.get(f"{API_BASE}/{method}", params=params)
            if response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", "60"))
                if retry_after > MAX_RETRY_AFTER_SECONDS:
                    raise SlackApiError(f"{method} rate limited, Retry-After {retry_after}s exceeds {MAX_RETRY_AFTER_SECONDS}s")
                await asyncio.sleep(retry_after)
                continue
            response.raise_for_status()
            body = response.json()
            # Slack reports method-level errors as HTTP 200 + ok:false.
            if not body.get("ok"):
                raise SlackApiError(f"{method}: {body.get('error', 'unknown error')}")
            return body
        raise SlackApiError(f"{method} still rate limited after {MAX_ATTEMPTS} attempts")

    async def _member_channels(self, client: httpx.AsyncClient) -> list[dict]:
        """Only channels the bot has been invited into — each invite is the
        workspace's own explicit choice of what this app may read."""
        channels: list[dict] = []
        cursor = None
        while True:
            params = {"types": "public_channel,private_channel", "exclude_archived": "true", "limit": 200}
            if cursor:
                params["cursor"] = cursor
            body = await self._call(client, "conversations.list", params)
            channels.extend(c for c in body.get("channels", []) if c.get("is_member"))
            cursor = (body.get("response_metadata") or {}).get("next_cursor")
            if not cursor or len(channels) >= settings.slack_max_channels:
                return channels[: settings.slack_max_channels]

    async def _channel_signals(self, client: httpx.AsyncClient, channel: dict, oldest: str) -> list[dict]:
        signals: list[dict] = []
        cursor = None
        for _ in range(settings.slack_max_pages_per_channel):
            params = {"channel": channel["id"], "oldest": oldest, "limit": 200}
            if cursor:
                params["cursor"] = cursor
            body = await self._call(client, "conversations.history", params)
            signals.extend(s for m in body.get("messages", []) if (s := _message_to_signal(channel, m)) is not None)
            cursor = (body.get("response_metadata") or {}).get("next_cursor")
            if not body.get("has_more") or not cursor:
                break
        return signals


def _message_to_signal(channel: dict, message: dict) -> dict | None:
    if message.get("subtype") not in _KEEP_SUBTYPES or message.get("bot_id"):
        return None
    text = _clean(message.get("text") or "")
    if not text or not message.get("ts"):
        return None
    engagement = int(message.get("reply_count") or 0) + sum(int(r.get("count") or 0) for r in message.get("reactions") or [])
    return {
        "source": SOURCE_NAME,
        "external_id": f"slack-{channel['id']}-{message['ts']}",
        "raw_text": f"Slack #{channel.get('name', channel['id'])}: {_snippet(text)}",
        "engagement": engagement,
        # Evidence (migration 0037). No URL: a private-workspace permalink
        # would only work for workspace members anyway.
        "published_at": datetime.fromtimestamp(float(message["ts"]), tz=timezone.utc),
        "query": f"#{channel.get('name', channel['id'])}",
        "collector": "slack-web-api",
    }
