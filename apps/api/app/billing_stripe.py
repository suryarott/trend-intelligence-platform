"""Stripe (US): Checkout to subscribe, the Customer Portal to change card, plan or cancel, and the webhook that reports the result.

Every Checkout session carries the organisation id (client_reference_id and the subscription's metadata), so each event names its
organisation without a lookup. The webhook listens for checkout.session.completed and customer.subscription.created/updated/
deleted; Stripe's own retries (Smart Retries, set in the Stripe dashboard) move a failed card through past_due before the
subscription ends. Signatures are checked with Stripe's library; the body is then read as plain JSON.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import stripe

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

PROVIDER = "stripe"
# Stripe subscription status -> ours (app/billing.py). "incomplete" (the first payment is still being confirmed) changes nothing.
STATUS = {
    "active": "active", "trialing": "active",
    "past_due": "past_due",
    "unpaid": "canceled", "canceled": "canceled", "incomplete_expired": "canceled", "paused": "canceled",
}
SUBSCRIPTION_EVENTS = ("customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted")


def _client() -> stripe.StripeClient:
    if not settings.stripe_secret_key:
        raise BillingNotConfiguredError("STRIPE_SECRET_KEY is not set")
    return stripe.StripeClient(settings.stripe_secret_key, http_client=stripe.HTTPXClient())


async def checkout_url(org: Organization, plan: str, return_url: str) -> str:
    """A Stripe Checkout page that subscribes the organisation to the plan's price."""
    metadata = {"organization_id": str(org.id), "plan": plan}
    params: dict = {
        "mode": "subscription",
        "line_items": [{"price": price_for_plan(plan), "quantity": 1}],
        "client_reference_id": str(org.id),
        "metadata": metadata,
        "subscription_data": {"metadata": metadata},
        "allow_promotion_codes": True,
        "success_url": f"{return_url}?checkout=done",
        "cancel_url": return_url,
    }
    if org.billing_customer_id:
        params["customer"] = org.billing_customer_id
    session = await _client().v1.checkout.sessions.create_async(params)
    return session.url


async def portal_url(org: Organization, return_url: str) -> str:
    """Stripe's Customer Portal for the organisation's customer (change card or plan, cancel, invoices)."""
    if not org.billing_customer_id:
        raise BillingEventError("This organisation has no Stripe customer yet: subscribe first")
    session = await _client().v1.billing_portal.sessions.create_async({"customer": org.billing_customer_id, "return_url": return_url})
    return session.url


def verified_event(payload: bytes, signature: str | None) -> dict:
    """The event, once its Stripe-Signature header proves Stripe sent it (raises BillingEventError otherwise)."""
    if not settings.stripe_webhook_secret:
        raise BillingNotConfiguredError("STRIPE_WEBHOOK_SECRET is not set")
    try:
        stripe.WebhookSignature.verify_header(payload.decode("utf-8"), signature, settings.stripe_webhook_secret, tolerance=300)
    except (stripe.SignatureVerificationError, UnicodeDecodeError) as exc:
        raise BillingSignatureError("Invalid Stripe signature") from exc
    return json.loads(payload)


def _timestamp(value: int | None) -> datetime | None:
    return datetime.fromtimestamp(value, tz=timezone.utc) if value else None


PAID_CHECKOUT = ("paid", "no_payment_required")


def _from_checkout(event: dict) -> SubscriptionUpdate | None:
    """None while the first payment has not cleared (a bank debit, say): the subscription events report it when it does."""
    session = event["data"]["object"]
    if session.get("payment_status") not in PAID_CHECKOUT:
        return None
    return SubscriptionUpdate(
        provider=PROVIDER, event_id=event["id"], event_type=event["type"],
        organization_id=parse_organization_id(session.get("client_reference_id")),
        status="active", plan=None,  # the subscription events carry the price, so the plan is read there
        customer_id=session.get("customer"), subscription_id=session.get("subscription"), current_period_end=None,
        occurred_at=event_time(event.get("created")),
    )


def _from_subscription(event: dict) -> SubscriptionUpdate | None:
    subscription = event["data"]["object"]
    status = STATUS.get(subscription["status"])
    if status is None:
        return None
    item = subscription["items"]["data"][0]
    return SubscriptionUpdate(
        provider=PROVIDER, event_id=event["id"], event_type=event["type"],
        organization_id=parse_organization_id((subscription.get("metadata") or {}).get("organization_id")),
        status="canceled" if event["type"] == "customer.subscription.deleted" else status,
        plan=plan_for_price(item["price"]["id"]),
        customer_id=subscription.get("customer"), subscription_id=subscription["id"],
        # Newer API versions keep the period on the item, older ones on the subscription.
        current_period_end=_timestamp(item.get("current_period_end") or subscription.get("current_period_end")),
        occurred_at=event_time(event.get("created")),
    )


def subscription_update(event: dict) -> SubscriptionUpdate | None:
    """Our update for a verified event, or None for an event that changes no plan or status."""
    if event["type"] == "checkout.session.completed":
        return _from_checkout(event)
    if event["type"] in SUBSCRIPTION_EVENTS:
        return _from_subscription(event)
    return None
