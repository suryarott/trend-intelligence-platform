"""§9 Client Onboarding — organization detail (industry/market/price
position), the Org Setup screen. Sprint 0's /auth/signup already created
the bare organization row; this fills in the rest during onboarding.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_ADMIN_ONLY, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import Organization

router = APIRouter(prefix="/organizations", tags=["organizations"])


class OrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    industry: str | None
    primary_market: str | None
    price_position: str | None
    status: str

    class Config:
        from_attributes = True


class OrganizationUpdateRequest(BaseModel):
    name: str | None = None
    industry: str | None = None
    primary_market: str | None = None
    price_position: str | None = None


@router.get("/me", response_model=OrganizationResponse)
async def get_my_organization(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OrganizationResponse:
    org = await db.get(Organization, current_user.organization_id)
    if org is None:
        # RLS means this can only happen if the org genuinely doesn't exist,
        # never as a cross-tenant leak — a mismatched org_id in the token
        # would just see zero rows here, same as any other tenant's data.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return OrganizationResponse.model_validate(org)


@router.patch("/me", response_model=OrganizationResponse)
async def update_my_organization(
    payload: OrganizationUpdateRequest,
    # §34: "Manage own org settings" is client_admin-only (❌ for
    # client_manager and viewer).
    current_user: CurrentUser = Depends(require_role(*CLIENT_ADMIN_ONLY)),
    db: AsyncSession = Depends(get_db),
) -> OrganizationResponse:
    org = await db.get(Organization, current_user.organization_id)
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(org, field, value)
    await db.commit()
    await db.refresh(org)
    return OrganizationResponse.model_validate(org)
