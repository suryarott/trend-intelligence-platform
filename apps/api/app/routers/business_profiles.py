"""§16 Business Profile — audience/geography/brand-constraint info that
feeds the Client Knowledge Graph. Sprint 0's /auth/signup already creates
an empty row per org; this fills it in during onboarding.

Route keeps the org_id path param from the source blueprint's API list
rather than collapsing to "/me" like organizations.py, but every call
still double-checks it matches the caller's own org (see _ensure_own_org)
— RLS would block a cross-org row at the DB layer regardless, but a plain
403 here is a clearer signal than the 404 a blocked SELECT would produce.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import BusinessProfile
from app.routers.admin_stores import publish_competitor_domains

router = APIRouter(prefix="/business-profiles", tags=["business-profiles"])


class BusinessProfileResponse(BaseModel):
    organization_id: uuid.UUID
    audience_description: str | None
    geography: list[str] | None
    price_position: str | None
    brand_constraints: list[str] | None
    competitors: list[str] | None

    class Config:
        from_attributes = True


class BusinessProfileUpdateRequest(BaseModel):
    audience_description: str | None = None
    geography: list[str] | None = None
    price_position: str | None = None
    brand_constraints: list[str] | None = None
    competitors: list[str] | None = None


def _ensure_own_org(org_id: uuid.UUID, current_user: CurrentUser) -> None:
    if org_id != current_user.organization_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot access another organization's business profile",
        )


@router.get("/{org_id}", response_model=BusinessProfileResponse)
async def get_business_profile(
    org_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BusinessProfileResponse:
    _ensure_own_org(org_id, current_user)
    profile = await db.get(BusinessProfile, org_id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Business profile not found")
    return BusinessProfileResponse.model_validate(profile)


@router.put("/{org_id}", response_model=BusinessProfileResponse)
async def update_business_profile(
    org_id: uuid.UUID,
    payload: BusinessProfileUpdateRequest,
    # §34: "Edit business profile" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> BusinessProfileResponse:
    _ensure_own_org(org_id, current_user)
    profile = await db.get(BusinessProfile, org_id)
    if profile is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Business profile not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(profile, field, value)
    if payload.competitors:
        await publish_competitor_domains(db, payload.competitors)  # competitor domains queue for Admin -> Stores (pending)
    await db.commit()
    # §16 "Update triggers: ... business profile edit" — event-driven graph
    # rebuild, not waiting for a scheduled job to notice. Imported here, not
    # at module level: app.tasks.client_graph -> app.worker -> (via
    # app.tasks.catalog, transitively) back to this dependency chain is a
    # genuine circular import, not just an ordering issue (hit for real the
    # first time app.main tried to load).
    from app.tasks.client_graph import build_client_graph_task

    build_client_graph_task.delay(str(org_id))
    # No db.refresh() here: SET LOCAL app.current_org is transaction-scoped
    # (app/db.py::set_tenant), so a post-commit refresh() would open a new
    # transaction with no tenant context and get blocked by this table's RLS
    # policy. AsyncSessionLocal already has expire_on_commit=False (app/db.py),
    # and SQLAlchemy populates server-side onupdate defaults via RETURNING at
    # commit time, so `profile` already reflects the write without one.
    return BusinessProfileResponse.model_validate(profile)
