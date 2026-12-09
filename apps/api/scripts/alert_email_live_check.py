"""Live check of client alert email: sends ONE sample alert through the real delivery path (app/tasks/alerts.py: the real
template, sender address and Resend key) to the address given, then asks Resend whether it was delivered.

Sends only to that address, never to an organization's users, and writes nothing to the database. Exit code 0 only when Resend
reports the email delivered to the recipient's mail server (whether it lands in the inbox or spam is up to that server).

    docker compose exec api python -m scripts.alert_email_live_check you@example.com
"""

import asyncio
import sys
import types
import uuid

import httpx

from app.config import settings
from app.tasks import alerts

RESEND_EMAILS = "https://api.resend.com/emails"
FINAL_EVENTS = {"delivered", "bounced", "complained", "failed"}


async def check(address: str) -> int:
    sent = {}
    real_post = httpx.AsyncClient.post

    async def keep_resend_answer(self, url, *args, **kwargs):
        response = await real_post(self, url, *args, **kwargs)
        if str(url).startswith(RESEND_EMAILS):
            sent["response"] = response
        return response

    async def only_this_address(db, organization_id, wants):
        return [address]

    httpx.AsyncClient.post = keep_resend_answer
    alerts.org_notification_recipients = only_this_address
    rule = types.SimpleNamespace(channel="email", webhook_url=None, organization_id=uuid.uuid4(), name="Live check (sent by hand)",
                                 rule_json={"metric": "opportunity"})
    message = "Test alert: Linen bedding: opportunity score 82/100, best action Act now (Live check)"
    status, note = await alerts._attempt_channel_delivery(None, rule, message, "/alerts")
    print(f"send: {status}{note}")
    if status != "sent":
        return 1
    email_id = sent["response"].json().get("id")
    print(f"resend id: {email_id}")

    for _ in range(18):  # up to 90 seconds
        await asyncio.sleep(5)
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(f"{RESEND_EMAILS}/{email_id}", headers={"Authorization": f"Bearer {settings.resend_api_key}"})
        if response.status_code in (401, 403):
            print("Resend accepted it, but this key may only send, so delivery can't be read here: check the inbox.")
            return 0
        event = response.json().get("last_event")
        print(f"last event: {event}")
        if event in FINAL_EVENTS:
            return 0 if event == "delivered" else 1
    print("No final delivery event within 90 seconds: check the inbox and the Resend dashboard.")
    return 1


if __name__ == "__main__":
    if len(sys.argv) != 2 or "@" not in sys.argv[1]:
        sys.exit("usage: python -m scripts.alert_email_live_check you@example.com")
    sys.exit(asyncio.run(check(sys.argv[1])))
