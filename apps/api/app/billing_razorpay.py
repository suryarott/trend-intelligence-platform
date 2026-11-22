"""Razorpay (India): a Subscription per organisation, paid on Razorpay's hosted page, and the webhook that reports the result.

The subscription's notes carry the organisation id, so each event names its organisation. Razorpay retries a failed charge
(subscription.pending) and halts the subscription when retries run out (subscription.halted): halted counts as canceled, so the
organisation is lapsed until it pays again. Razorpay has no customer portal: changing or cancelling a plan is done by us in the
Razorpay dashboard for now. Signatures are an HMAC-SHA256 of the raw body with the webhook secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone

import httpx

from app.billing import (
    BillingEventError,
    BillingNotConfiguredError,
    BillingSignatureError,
    SubscriptionUpdate,
    event_time,
    parse_organization_id,
    plan_for_price,
    price_for_plan,
)
from app.config import settings
from app.models import Organization

PROVIDER = "razorpay"
API_URL = "https://api.razorpay.com/v1"
# [ASSUMPTION] Razorpay requires a number of billing cycles: 120 monthly charges (10 years) stands for "until cancelled".
TOTAL_CYCLES = 120
# Razorpay subscription event -> ours (app/billing.py). Others (authenticated, updated) change nothing.
STATUS = {
    "subscription.activated": "active", "subscription.charged": "active", "subscription.resumed": "active",
    "subscription.pending": "past_due",
    "subscription.halted": "canceled", "subscription.cancelled": "canceled", "subscription.completed": "canceled",
    "subscription.paused": "canceled",
}


def _auth() -> tuple[str, str]:
    if not (settings.razorpay_key_id and settings.razorpay_key_secret):
        raise BillingNotConfiguredError("RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET are not set")
    return settings.razorpay_key_id, settings.razorpay_key_secret


async def checkout_url(org: Organization, plan: str, return_url: str) -> str:
    """Razorpay's hosted payment page for a new subscription to the plan (return_url: Razorpay returns from its own page)."""
    body = {
        "plan_id": price_for_plan(plan),
        "total_count": TOTAL_CYCLES,
        "customer_notify": 1,
        "notes": {"organization_id": str(org.id), "plan": plan},
    }
    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.post(f"{API_URL}/subscriptions", json=body, auth=_auth())
    if response.status_code >= 400:
        raise BillingEventError(f"Razorpay refused the subscription: HTTP {response.status_code} {response.text[:200]}")
    return response.json()["short_url"]


def verified_event(payload: bytes, signature: str | None) -> dict:
    """The event, once its X-Razorpay-Signature header proves Razorpay sent it (raises BillingEventError otherwise)."""
    if not settings.razorpay_webhook_secret:
        raise BillingNotConfiguredError("RAZORPAY_WEBHOOK_SECRET is not set")
    expected = hmac.new(settings.razorpay_webhook_secret.encode(), payload, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature):
        raise BillingSignatureError("Invalid Razorpay signature")
    return json.loads(payload)


def subscription_update(event: dict, event_id: str | None) -> SubscriptionUpdate | None:
    """Our update for a verified event (event_id: the X-Razorpay-Event-Id header), or None for one that changes nothing."""
    status = STATUS.get(event.get("event"))
    if status is None:
        return None
    if not event_id:
        raise BillingEventError("The Razorpay event has no X-Razorpay-Event-Id")
    subscription = event["payload"]["subscription"]["entity"]
    notes = subscription.get("notes")  # Razorpay sends [] rather than {} when a subscription has no notes
    current_end = subscription.get("current_end")
    return SubscriptionUpdate(
        provider=PROVIDER, event_id=event_id, event_type=event["event"],
        organization_id=parse_organization_id(notes.get("organization_id") if isinstance(notes, dict) else None),
        status=status, plan=plan_for_price(subscription["plan_id"]),
        customer_id=subscription.get("customer_id"), subscription_id=subscription["id"],
        current_period_end=datetime.fromtimestamp(current_end, tz=timezone.utc) if current_end else None,
        occurred_at=event_time(event.get("created_at")),
    )
