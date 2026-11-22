"""The weekly brief to a client's Slack channel through a Slack incoming webhook (https://api.slack.com/messaging/webhooks).

The client creates the webhook in their own workspace and pastes its URL on the Reports page; we only ever POST to it. No Slack app,
no OAuth and no reading of their workspace, so none of Slack's terms on storing workspace data apply. The URL is a credential (anyone
holding it can post to that channel), so it is stored encrypted (app/crypto.py, migration 0101).

Same "fail loudly" convention as app/email.py: every failure raises SlackDeliveryError with a reason the client can act on.
"""

from __future__ import annotations

from urllib.parse import urlsplit

import httpx

from app.webhook_safety import webhook_url_problem

SLACK_WEBHOOK_HOST = "hooks.slack.com"
_TIMEOUT_SECONDS = 10.0


class SlackDeliveryError(Exception):
    """The address is not a Slack webhook, or Slack refused or failed the message."""


def slack_url_problem(url: str) -> str | None:
    """None when the address is a Slack incoming webhook, otherwise why not, in a sentence for the client. Only Slack's own host is
    accepted: this is a Slack setting, not a general webhook (alert rules have those)."""
    parts = urlsplit((url or "").strip())
    if parts.scheme != "https" or parts.hostname != SLACK_WEBHOOK_HOST or not parts.path.startswith("/services/"):
        return "Paste the Slack incoming webhook address, which starts with https://hooks.slack.com/services/."
    return None


def slack_hint(url: str) -> str:
    """The masked address the Reports page shows: the host and the last 4 characters, never the secret part."""
    return f"{SLACK_WEBHOOK_HOST}/…{url.strip().rstrip('/')[-4:]}"


async def send_slack(webhook_url: str, text: str) -> None:
    """Post `text` (Slack mrkdwn) to the webhook. Checked again before each send: the network check can change with DNS."""
    if not text.strip():
        raise SlackDeliveryError("empty message")
    problem = slack_url_problem(webhook_url) or await webhook_url_problem(webhook_url)
    if problem:
        raise SlackDeliveryError(problem)
    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        response = await client.post(webhook_url.strip(), json={"text": text})
    # Slack answers 200 "ok"; a deleted webhook is 404 "no_service", a removed channel 410 "channel_is_archived" and so on.
    if response.status_code != 200:
        raise SlackDeliveryError(f"Slack {response.status_code}: {response.text[:200]}")
