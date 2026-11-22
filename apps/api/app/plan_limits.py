"""Plan limits in the API (app/plans.py): products in the catalogue, products whose prices are followed, and users.

A refusal is HTTP 402 with a sentence that names the plan and points to the Billing page; nothing already there is removed when an
organisation is over a limit (after a downgrade, say), it just cannot add more. Market ideas (status watchlist) are not catalogue
and never count. Each check reads the organisation's current row, so a plan change applies at once.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.market_watchlist import WATCH_STATUS
from app.models import Organization, OrganizationInvite, Product, ProductPriceTracking, User
from app.org_status import ACTIVE_USER
from app.plans import LAPSED, access_state, get_plan

UPGRADE_HINT = "Upgrade on the Billing page."
LAPSED_DETAIL = "Your subscription has ended, so nothing new can be added. Renew it on the Billing page."


def plan_limit_error(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail=detail)


def is_lapsed(org: Organization, now: datetime) -> bool:
    return access_state(org.plan, org.billing_status, org.trial_ends_at, now) == LAPSED


async def catalogue_count(db: AsyncSession, org: Organization) -> int:
    return await db.scalar(
        select(func.count()).select_from(Product).where(Product.organization_id == org.id, Product.status != WATCH_STATUS)
    ) or 0


async def price_tracked_count(db: AsyncSession, org: Organization) -> int:
    return await db.scalar(
        select(func.count()).select_from(ProductPriceTracking).where(
            ProductPriceTracking.organization_id == org.id, ProductPriceTracking.status == "active"
        )
    ) or 0


async def seat_count(db: AsyncSession, org: Organization, now: datetime) -> int:
    """Active members plus open invites: an invite holds its seat until it is accepted, revoked or expires."""
    members = await db.scalar(
        select(func.count()).select_from(User).where(User.organization_id == org.id, User.status == ACTIVE_USER)
    ) or 0
    invites = await db.scalar(
        select(func.count()).select_from(OrganizationInvite).where(
            OrganizationInvite.organization_id == org.id,
            OrganizationInvite.accepted_at.is_(None),
            OrganizationInvite.revoked_at.is_(None),
            OrganizationInvite.expires_at > now,
        )
    ) or 0
    return members + invites


async def product_room(db: AsyncSession, org: Organization, now: datetime) -> int:
    """How many new catalogue products the organisation may add now: 0 when its billing lapsed."""
    if is_lapsed(org, now):
        return 0
    return max(0, get_plan(org.plan).products - await catalogue_count(db, org))


def product_limit_message(org: Organization, now: datetime) -> str:
    """Why no more products can be added: the billing lapsed, or the plan's product limit is reached."""
    if is_lapsed(org, now):
        return LAPSED_DETAIL
    plan = get_plan(org.plan)
    return f"Your {plan.name} plan tracks up to {plan.products} products. {UPGRADE_HINT}"


async def require_product_room(db: AsyncSession, org: Organization) -> None:
    now = datetime.now(timezone.utc)
    if await product_room(db, org, now) <= 0:
        raise plan_limit_error(product_limit_message(org, now))


async def require_price_tracking_room(db: AsyncSession, org: Organization) -> None:
    if is_lapsed(org, datetime.now(timezone.utc)):
        raise plan_limit_error(LAPSED_DETAIL)  # following a price starts a paid search at once
    plan = get_plan(org.plan)
    if await price_tracked_count(db, org) >= plan.price_tracked:
        raise plan_limit_error(
            f"Your {plan.name} plan follows prices for up to {plan.price_tracked} products. "
            f"Stop following one first, or {UPGRADE_HINT[0].lower()}{UPGRADE_HINT[1:]}"
        )


async def require_seat(db: AsyncSession, org: Organization) -> None:
    now = datetime.now(timezone.utc)
    if is_lapsed(org, now):
        raise plan_limit_error(LAPSED_DETAIL)
    plan = get_plan(org.plan)
    if await seat_count(db, org, now) >= plan.users:
        raise plan_limit_error(
            f"Your {plan.name} plan has {plan.users} user{'s' if plan.users != 1 else ''}, counting open invites. {UPGRADE_HINT}"
        )
