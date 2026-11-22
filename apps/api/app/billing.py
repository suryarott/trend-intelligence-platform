"""Subscriptions: which payment provider this server uses, which provider price is which plan, and applying a provider's event.

One market per server (app/config.py MARKET), so one provider: Stripe for US, Razorpay for India. Each provider module
(app/billing_stripe.py, app/billing_razorpay.py) only verifies its webhook signature and turns the event into a SubscriptionUpdate;
apply_update() below is the one place an organisation's billing columns change after a payment. Every event id is recorded in
billing_events first, so a redelivered event (both providers retry until they get a 2xx) changes nothing.

Provider statuses are reduced to three (app/plans.py reads them): active, past_due (a payment failed and the provider is retrying)
and canceled (the subscription ended or retries ran out: the organisation is lapsed).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import BillingEvent, Organization
from app.plans import get_plan

PROVIDER_FOR_MARKET = {"US": "stripe", "IN": "razorpay"}
BILLING_STATUSES = ("active", "past_due", "canceled")


class BillingNotConfiguredError(RuntimeError):
    """A key, webhook secret or plan price the request needs is not set on this server."""


class BillingEventError(ValueError):
    """A provider call or event lacks what we need (an unknown organisation or price, a refused request)."""


class BillingSignatureError(BillingEventError):
    """A webhook's signature does not prove the provider sent it."""


@dataclass(frozen=True)
class SubscriptionUpdate:
    provider: str
    event_id: str
    event_type: str
    organization_id: uuid.UUID
    status: str  # one of BILLING_STATUSES
    plan: str | None  # None when the event does not say which price it is for
    customer_id: str | None
    subscription_id: str | None
    current_period_end: datetime | None
    occurred_at: datetime  # when the provider created the event: an older one than the last applied is stale


def active_provider() -> str:
    """stripe or razorpay, from MARKET; any other market is a configuration bug."""
    provider = PROVIDER_FOR_MARKET.get(settings.market)
    if provider is None:
        raise BillingNotConfiguredError(f"No payment provider for market {settings.market!r}")
    return provider


def plan_prices() -> dict[str, str]:
    """plan -> the provider's price (Stripe) or plan (Razorpay) id, from BILLING_PLAN_PRICES ("starter=price_1,growth=price_2")."""
    prices: dict[str, str] = {}
    for pair in filter(None, (p.strip() for p in settings.billing_plan_prices.split(","))):
        plan, sep, price_id = (part.strip() for part in pair.partition("="))
        if not sep or not price_id:
            raise BillingNotConfiguredError(f"BILLING_PLAN_PRICES entry {pair!r} is not plan=price_id")
        if not get_plan(plan).self_serve:
            raise BillingNotConfiguredError(f"BILLING_PLAN_PRICES names {plan!r}, which clients cannot buy")
        prices[plan] = price_id
    return prices


def price_for_plan(plan: str) -> str:
    price_id = plan_prices().get(plan)
    if price_id is None:
        raise BillingNotConfiguredError(f"No provider price is set for the {plan} plan (BILLING_PLAN_PRICES)")
    return price_id


def plan_for_price(price_id: str) -> str:
    for plan, configured in plan_prices().items():
        if configured == price_id:
            return plan
    raise BillingEventError(f"Price {price_id!r} is not one of this server's plans (BILLING_PLAN_PRICES)")


def event_time(value: int | None) -> datetime:
    """The provider's event creation time (Unix seconds); an event without one cannot be ordered, so it is refused."""
    if not value:
        raise BillingEventError("The event has no creation time")
    return datetime.fromtimestamp(int(value), tz=timezone.utc)


def parse_organization_id(value: str | None) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise BillingEventError(f"The event names no organisation ({value!r})") from exc


async def record_event(db: AsyncSession, update: SubscriptionUpdate) -> bool:
    """Adds the event id to this transaction; False when it was already applied."""
    inserted = await db.scalar(
        pg_insert(BillingEvent)
        .values(provider=update.provider, event_id=update.event_id, event_type=update.event_type)
        .on_conflict_do_nothing()
        .returning(BillingEvent.event_id)
    )
    return inserted is not None


async def apply_update(db: AsyncSession, update: SubscriptionUpdate) -> bool:
    """Writes the update onto its organisation and commits; False (nothing changed) for a redelivered event."""
    if update.status not in BILLING_STATUSES:
        raise BillingEventError(f"Unknown billing status {update.status!r}")
    if not await record_event(db, update):
        await db.rollback()
        return False
    org = await db.get(Organization, update.organization_id)
    if org is None or org.status == "platform":
        raise BillingEventError(f"Organisation {update.organization_id} does not exist")
    if org.billing_event_at is not None and update.occurred_at < org.billing_event_at:
        # Providers do not deliver in order: a late, older event (a retried past_due after the cancellation) must not undo a newer one.
        await db.commit()  # keeps the event id, so its redeliveries are skipped too
        return False
    org.billing_event_at = update.occurred_at
    org.billing_status = update.status
    org.billing_provider = update.provider
    if update.plan is not None:
        org.plan = update.plan
    if update.customer_id is not None:
        org.billing_customer_id = update.customer_id
    if update.subscription_id is not None:
        org.billing_subscription_id = update.subscription_id
    if update.current_period_end is not None:
        org.current_period_end = update.current_period_end
    await db.commit()
    return True
