"""Best sellers in the client's market (app/bestsellers.py): the Amazon US Best Sellers charts of the industries the client chose, with how
each product's rank moved since the previous weekly snapshot."""

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.bestsellers import ChartOut, charts_for
from app.db import get_db
from app.models import Organization

router = APIRouter(prefix="/bestsellers", tags=["bestsellers"])


@router.get("", response_model=list[ChartOut])
async def list_bestsellers(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ChartOut]:
    """One chart per Amazon department in the client's industries (all charts when it has chosen none yet)."""
    industries = await db.scalar(select(Organization.industries).where(Organization.id == current_user.organization_id))
    return await charts_for(db, list(industries or []))
