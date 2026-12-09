"""§9 Client Onboarding — organization detail (industry/market/price
position), the Org Setup screen. Sprint 0's /auth/signup already created
the bare organization row; this fills in the rest during onboarding.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_ADMIN_ONLY, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.market_ideas import INDUSTRIES
from app.market_watchlist import sync_watchlist
from app.google_ranks import normalize_domain
from app.models import Organization

router = APIRouter(prefix="/organizations", tags=["organizations"])


class OrganizationResponse(BaseModel):
    id: uuid.UUID
    name: str
    industry: str | None
    industries: list[str]
    primary_market: str | None
    price_position: str | None
    website_domain: str | None = None
    status: str

    class Config:
        from_attributes = True


class OrganizationUpdateRequest(BaseModel):
    name: str | None = None
    # Every industry the client sells into; each adds its product ideas to
    # their market-idea list (app/market_watchlist.py).
    industries: list[str] | None = Field(None, max_length=len(INDUSTRIES) + 1)
    primary_market: str | None = None
    price_position: str | None = None
    # The client's own website for the Google rank tracker: a domain (example.com); a link is cut to its domain, blank clears it.
    website_domain: str | None = Field(None, max_length=300)

    @field_validator("website_domain")
    @classmethod
    def _domain(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        domain = normalize_domain(value)
        if domain is None:
            raise ValueError("Enter your website's domain, like example.com")
        return domain

    @field_validator("industries")
    @classmethod
    def _known_industries(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        normalized = [v.strip() for v in value if v.strip()]
        if not normalized:
            raise ValueError("Pick at least one industry")
        unique: list[str] = []
        seen: set[str] = set()
        for industry in normalized:
            key = industry.casefold()
            if key not in seen:
                unique.append(industry)
                seen.add(key)
        custom = [v for v in unique if v not in INDUSTRIES]
        if len(custom) > 1:
            raise ValueError("Choose at most one custom industry")
        if any(
            len(v) > 80 or len(v) < 2 or not all(char.isprintable() for char in v) or v.casefold() == "other"
            for v in custom
        ):
            raise ValueError("Custom industry must be 2–80 printable characters")
        return unique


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
    fields = payload.model_dump(exclude_unset=True)
    for field, value in fields.items():
        setattr(org, field, value)
    if fields.get("industries"):
        org.industry = fields["industries"][0]
        await sync_watchlist(db, org.id, fields["industries"])
    await db.commit()
    await db.refresh(org)
    return OrganizationResponse.model_validate(org)
