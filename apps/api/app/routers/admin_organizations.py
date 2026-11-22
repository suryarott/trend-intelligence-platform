"""§27.19 Admin Client Management — "Org | Plan | Products | Onboarded? |
Health | Actions", [View]/[Suspend].

The org list itself needs genuinely cross-tenant reads (every org's own
product count and business-profile completeness) that no `app_user`
session could ever produce — one request can only ever be scoped to one
org's RLS context. This is the one place in the whole admin surface that
uses get_admin_db() (app_admin, BYPASSRLS, SELECT-only — migration 0013);
every other admin router reads platform-wide tables that were never
RLS'd in the first place. See app/models.py's module docstring.

"Plan" is the organisation's billing plan (migration 0101, app/plans.py), with its
billing status and a pilot's end date; PUT /{id}/plan lets an admin grant a plan
(a pilot, or an enterprise deal invoiced by hand) or move a pilot's end. "Health" IS shown, as
a documented heuristic (status + has-a-product), not a spec'd formula —
the source document names this column in its wireframe but never defines
how to compute it.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db, get_db
from app.models import BusinessProfile, Organization, Product
from app.plans import PLANS

router = APIRouter(prefix="/admin/organizations", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")


class AdminOrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    product_count: int
    # BusinessProfile always exists post-signup (created alongside the
    # org — app/routers/auth.py) but "onboarded" means it's actually been
    # filled in, not merely that the empty row exists.
    onboarded: bool
    # 'green' | 'yellow' | 'red' — see module docstring.
    health: str
    created_at: str
    plan: str
    billing_status: str
    trial_ends_at: datetime | None


@router.get("", response_model=list[AdminOrganizationResponse])
async def list_organizations(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> list[AdminOrganizationResponse]:
    orgs = (
        (await admin_db.execute(select(Organization).where(Organization.status != "platform")))
        .scalars()
        .all()
    )
    if not orgs:
        return []
    org_ids = [o.id for o in orgs]

    product_counts = dict(
        (
            await admin_db.execute(
                select(Product.organization_id, func.count())
                .where(Product.organization_id.in_(org_ids), Product.status != "watchlist")  # market ideas aren't catalogue
                .group_by(Product.organization_id)
            )
        ).all()
    )
    onboarded_ids = set(
        (
            await admin_db.execute(
                select(BusinessProfile.organization_id).where(
                    BusinessProfile.organization_id.in_(org_ids),
                    BusinessProfile.audience_description.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )

    results = []
    for org in orgs:
        product_count = product_counts.get(org.id, 0)
        if org.status == "suspended":
            health = "red"
        elif product_count == 0:
            health = "yellow"
        else:
            health = "green"
        results.append(
            AdminOrganizationResponse(
                id=org.id,
                name=org.name,
                status=org.status,
                product_count=product_count,
                onboarded=org.id in onboarded_ids,
                health=health,
                created_at=org.created_at.isoformat(),
                plan=org.plan,
                billing_status=org.billing_status,
                trial_ends_at=org.trial_ends_at,
            )
        )
    return results


class OrganizationStatusUpdate(BaseModel):
    status: str  # 'active' | 'suspended'


@router.put("/{organization_id}", response_model=AdminOrganizationResponse)
async def update_organization_status(
    organization_id: uuid.UUID,
    payload: OrganizationStatusUpdate,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AdminOrganizationResponse:
    """§27.19's [Suspend] action. Writes through the ordinary app_user
    session, not app_admin (which is SELECT-only by design) — organizations
    has no RLS policy of its own to bypass, so app_user can write here
    just fine; get_current_user()'s set_tenant() call is a no-op against
    this table either way.
    """
    if payload.status not in ("active", "suspended"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="status must be active or suspended")
    org = await db.get(Organization, organization_id)
    if org is None or org.status == "platform":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    previous_status = org.status
    org.status = payload.status
    await write_audit_log(
        db, current_user.user_id, action=f"organization.{payload.status}", entity_type="organization",
        entity_id=org.id, organization_id=org.id, details={"previous_status": previous_status},
    )
    await db.commit()
    return await _one_organization(db, org)


async def _one_organization(db: AsyncSession, org: Organization) -> AdminOrganizationResponse:
    product_count = await db.scalar(
        select(func.count()).select_from(Product).where(
            Product.organization_id == org.id, Product.status != "watchlist"
        )
    )
    profile = await db.get(BusinessProfile, org.id)
    health = "red" if org.status == "suspended" else ("green" if product_count else "yellow")
    return AdminOrganizationResponse(
        id=org.id,
        name=org.name,
        status=org.status,
        product_count=product_count or 0,
        onboarded=bool(profile and profile.audience_description),
        health=health,
        created_at=org.created_at.isoformat(),
        plan=org.plan,
        billing_status=org.billing_status,
        trial_ends_at=org.trial_ends_at,
    )


class OrganizationPlanUpdate(BaseModel):
    plan: str
    trial_ends_at: datetime | None = None  # a pilot's end; None = no end. Ignored for other plans.


@router.put("/{organization_id}/plan", response_model=AdminOrganizationResponse)
async def update_organization_plan(
    organization_id: uuid.UUID,
    payload: OrganizationPlanUpdate,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AdminOrganizationResponse:
    """Grant a plan without a payment (a pilot, or an enterprise deal invoiced by hand) or move a pilot's end. A paid
    subscription's plan is set by the payment provider's events (app/billing.py), so it is refused here."""
    if payload.plan not in PLANS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"plan must be one of {', '.join(PLANS)}")
    if payload.trial_ends_at is not None and payload.trial_ends_at.tzinfo is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="trial_ends_at needs a time zone")
    org = await db.get(Organization, organization_id)
    if org is None or org.status == "platform":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    if org.billing_status in ("active", "past_due"):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This organization pays by subscription: its plan changes in the payment provider.")
    previous = {"plan": org.plan, "trial_ends_at": org.trial_ends_at.isoformat() if org.trial_ends_at else None}
    org.plan = payload.plan
    org.trial_ends_at = payload.trial_ends_at if payload.plan == "pilot" else None
    org.billing_status = "none"  # a granted plan replaces an ended subscription, so the organisation is no longer lapsed
    await write_audit_log(
        db, current_user.user_id, action="organization.plan", entity_type="organization", entity_id=org.id,
        organization_id=org.id, details={"previous": previous, "plan": org.plan,
                                         "trial_ends_at": org.trial_ends_at.isoformat() if org.trial_ends_at else None},
    )
    await db.commit()
    return await _one_organization(db, org)
