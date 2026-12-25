"""Plans and what each one allows (docs/Nexsys_Growth_and_Monetization_Plan.pdf section 4: priced by products tracked).

Limits follow what costs us money: catalogue products (AI extraction, matching, forecasts), products whose competitor prices are
followed (paid searches) and users. Prices are not here: they live in the payment provider (Stripe for US, Razorpay for India),
whose price/plan ids are configured per plan (app/config.py BILLING_*_PRICES).

Access (pure, tested in tests/test_plans.py):
  - active: a paid subscription, a running pilot, or a plan an admin granted without a subscription (invoiced by hand);
  - grace:  a payment failed and the provider is retrying the card; everything keeps working;
  - lapsed: the subscription was canceled, or a pilot passed its end date. The client can still sign in (to pay), but background
            jobs skip the organisation (app/org_status.py::active_organization_ids) and nothing can be added. A pilot does not lapse
            on a server where clients cannot pay yet (payments_connected): they would be cut off with no way back.
Suspend (Admin -> Organizations) stays a separate, manual switch that also refuses sign-in.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, false, func, or_

from app.config import settings
from app.models import Organization


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    products: int
    price_tracked: int
    users: int
    self_serve: bool  # a client can buy it on the Billing page; the others are granted by an admin


PLANS: dict[str, Plan] = {
    # Product caps 10 / 15 / 20 per client (owner, 2026-11-22). Followed prices never exceed the product cap.
    "pilot": Plan("pilot", "Pilot", products=15, price_tracked=15, users=5, self_serve=False),
    "starter": Plan("starter", "Starter", products=10, price_tracked=10, users=1, self_serve=True),
    "growth": Plan("growth", "Growth", products=15, price_tracked=15, users=5, self_serve=True),
    "scale": Plan("scale", "Scale", products=20, price_tracked=20, users=15, self_serve=True),
    # [ASSUMPTION] "Custom" in the plan document; these ceilings stop a runaway import, an admin raises them in code when a deal needs it.
    "enterprise": Plan("enterprise", "Agency / enterprise", products=2000, price_tracked=500, users=100, self_serve=False),
}

ACTIVE, GRACE, LAPSED = "active", "grace", "lapsed"
PILOT_DAYS = 30  # a new sign-up's free pilot (plan document: "30 days free for design partners")


def get_plan(key: str) -> Plan:
    """The plan for a key; an unknown key is a bug (the database CHECK allows only these), so it raises."""
    plan = PLANS.get(key)
    if plan is None:
        raise ValueError(f"Unknown plan {key!r}")
    return plan


def payments_connected() -> bool:
    """True when this server's market can take a payment and hear about it: plan prices, the provider's keys and its webhook secret."""
    keys = {
        "US": (settings.stripe_secret_key, settings.stripe_webhook_secret),
        "IN": (settings.razorpay_key_id, settings.razorpay_key_secret, settings.razorpay_webhook_secret),
    }.get(settings.market, ("",))
    return bool(settings.billing_plan_prices.strip()) and all(keys)


def access_state(plan: str, billing_status: str, trial_ends_at: datetime | None, now: datetime) -> str:
    """active, grace or lapsed for an organisation's billing columns (see module docstring)."""
    if billing_status == "canceled":
        return LAPSED
    if billing_status == "past_due":
        return GRACE
    if billing_status == "none" and plan == "pilot" and trial_ends_at is not None and trial_ends_at <= now and payments_connected():
        return LAPSED
    return ACTIVE


def lapsed_clause():
    """SQL twin of access_state(...) == LAPSED, for job loops; tests/test_plans.py checks the two agree."""
    return or_(
        Organization.billing_status == "canceled",
        and_(
            Organization.billing_status == "none",
            Organization.plan == "pilot",
            Organization.trial_ends_at.is_not(None),
            Organization.trial_ends_at <= func.now(),
        ) if payments_connected() else false(),
    )
