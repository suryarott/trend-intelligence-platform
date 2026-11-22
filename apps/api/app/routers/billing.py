"""Billing page and payment-provider webhooks (app/billing.py; plans and limits in app/plans.py).

GET  /billing                      the plan, its limits and what is used, for every member
POST /billing/checkout             a client admin starts a subscription: the provider's payment page to send the browser to
POST /billing/portal               a client admin manages it (Stripe's Customer Portal; Razorpay has none)
POST /billing/webhooks/stripe      Stripe's events (signature-checked, no session)
POST /billing/webhooks/razorpay    Razorpay's events (signature-checked, no session)

Only the provider of this server's market answers its webhook; the other route is 404.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app import billing_razorpay, billing_stripe
from app.auth.dependencies import CLIENT_ADMIN_ONLY, CurrentUser, get_current_user, require_role
from app.billing import (
    BillingEventError,
    BillingNotConfiguredError,
    BillingSignatureError,
    SubscriptionUpdate,
    active_provider,
    apply_update,
    plan_prices,
)
from app.db import get_db
from app.email import app_url
from app.models import Organization
from app.plan_limits import catalogue_count, price_tracked_count, seat_count
from app.plans import PLANS, access_state, get_plan

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/billing", tags=["billing"])
PROVIDERS = {"stripe": billing_stripe, "razorpay": billing_razorpay}


class Usage(BaseModel):
    used: int
    limit: int


class PlanOut(BaseModel):
    key: str
    name: str
    products: int
    price_tracked: int
    users: int
    purchasable: bool  # a client can buy it here: self-serve and priced on this server


class BillingOut(BaseModel):
    plan: str
    plan_name: str
    billing_status: str  # none | active | past_due | canceled
    access: str  # active | grace | lapsed (app/plans.py)
    provider: str
    trial_ends_at: datetime | None
    current_period_end: datetime | None
    can_manage: bool  # the Manage button: a Stripe customer exists
    products: Usage
    price_tracked: Usage
    users: Usage
    plans: list[PlanOut]


class CheckoutIn(BaseModel):
    plan: str


class RedirectOut(BaseModel):
    url: str


def _purchasable_plans() -> set[str]:
    try:
        return set(plan_prices())
    except BillingNotConfiguredError:
        logger.exception("billing: BILLING_PLAN_PRICES is malformed")
        return set()


async def _organization(db: AsyncSession, current_user: CurrentUser) -> Organization:
    org = await db.get(Organization, current_user.organization_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    return org


@router.get("", response_model=BillingOut)
async def get_billing(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> BillingOut:
    org = await _organization(db, current_user)
    plan, now, purchasable = get_plan(org.plan), datetime.now(timezone.utc), _purchasable_plans()
    provider = active_provider()
    return BillingOut(
        plan=plan.key, plan_name=plan.name, billing_status=org.billing_status,
        access=access_state(org.plan, org.billing_status, org.trial_ends_at, now), provider=provider,
        trial_ends_at=org.trial_ends_at, current_period_end=org.current_period_end,
        can_manage=provider == "stripe" and bool(org.billing_customer_id),
        products=Usage(used=await catalogue_count(db, org), limit=plan.products),
        price_tracked=Usage(used=await price_tracked_count(db, org), limit=plan.price_tracked),
        users=Usage(used=await seat_count(db, org, now), limit=plan.users),
        plans=[PlanOut(key=p.key, name=p.name, products=p.products, price_tracked=p.price_tracked, users=p.users,
                       purchasable=p.key in purchasable) for p in PLANS.values() if p.self_serve],
    )


@router.post("/checkout", response_model=RedirectOut)
async def start_checkout(
    payload: CheckoutIn,
    current_user: CurrentUser = Depends(require_role(*CLIENT_ADMIN_ONLY)),
    db: AsyncSession = Depends(get_db),
) -> RedirectOut:
    if payload.plan not in PLANS or not PLANS[payload.plan].self_serve:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose Starter, Growth or Scale.")
    org = await _organization(db, current_user)
    if org.billing_status in ("active", "past_due"):
        raise HTTPException(status.HTTP_409_CONFLICT, "You already have a subscription: change it with Manage subscription.")
    try:
        url = await PROVIDERS[active_provider()].checkout_url(org, payload.plan, app_url("/billing"))
    except BillingNotConfiguredError as exc:
        logger.warning("billing: checkout unavailable: %s", exc)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Online payment isn't set up yet. Please contact us to subscribe.") from exc
    except BillingEventError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    return RedirectOut(url=url)


@router.post("/portal", response_model=RedirectOut)
async def open_portal(
    current_user: CurrentUser = Depends(require_role(*CLIENT_ADMIN_ONLY)),
    db: AsyncSession = Depends(get_db),
) -> RedirectOut:
    if active_provider() != "stripe":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "To change or cancel your plan, please contact us.")
    org = await _organization(db, current_user)
    try:
        return RedirectOut(url=await billing_stripe.portal_url(org, app_url("/billing")))
    except BillingNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Online payment isn't set up yet.") from exc
    except BillingEventError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


def _require_provider(provider: str) -> None:
    if active_provider() != provider:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")


async def _apply(db: AsyncSession, update: SubscriptionUpdate | None) -> dict:
    if update is None:
        return {"applied": False}
    try:
        applied = await apply_update(db, update)
    except BillingEventError as exc:
        logger.error("billing: %s event %s not applied: %s", update.provider, update.event_id, exc)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    logger.info("billing: %s %s for %s -> %s (applied=%s)", update.provider, update.event_type, update.organization_id,
                update.status, applied)
    return {"applied": applied}


def _webhook_error(exc: Exception) -> HTTPException:
    """A bad signature is 401; a configuration gap is 503 and an event we cannot read is 400, so the provider retries both."""
    if isinstance(exc, BillingSignatureError):
        return HTTPException(status.HTTP_401_UNAUTHORIZED, str(exc))
    if isinstance(exc, BillingNotConfiguredError):
        logger.error("billing: webhook received but not configured: %s", exc)
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Billing is not configured")
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.post("/webhooks/stripe")
async def stripe_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    _require_provider("stripe")
    try:
        event = billing_stripe.verified_event(await request.body(), request.headers.get("Stripe-Signature"))
        update = billing_stripe.subscription_update(event)
    except (BillingEventError, BillingNotConfiguredError) as exc:
        raise _webhook_error(exc) from exc
    return await _apply(db, update)


@router.post("/webhooks/razorpay")
async def razorpay_webhook(request: Request, db: AsyncSession = Depends(get_db)) -> dict:
    _require_provider("razorpay")
    try:
        event = billing_razorpay.verified_event(await request.body(), request.headers.get("X-Razorpay-Signature"))
        update = billing_razorpay.subscription_update(event, request.headers.get("X-Razorpay-Event-Id"))
    except (BillingEventError, BillingNotConfiguredError) as exc:
        raise _webhook_error(exc) from exc
    return await _apply(db, update)
