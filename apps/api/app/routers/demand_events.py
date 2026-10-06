"""Demand-sensing events on the client's own products (app/demand_sensing.py, app/tasks/demand_sensing.py): what the app
shows on the Buy List and product pages, and acknowledging one so it stops being highlighted. Tenant-scoped by RLS."""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import DemandEvent, Product

router = APIRouter(prefix="/demand-events", tags=["demand-events"])

SHOW_DAYS = 45
MAX_EVENTS = 100


class DemandEventOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    kind: str
    headline: str
    details: dict
    created_at: datetime
    acknowledged: bool


@router.get("", response_model=list[DemandEventOut])
async def list_demand_events(
    product_id: uuid.UUID | None = Query(None, description="Only this product's events"),
    include_acknowledged: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DemandEventOut]:
    query = (
        select(DemandEvent, Product.name)
        .join(Product, Product.id == DemandEvent.product_id)
        .where(DemandEvent.created_at >= datetime.now(timezone.utc) - timedelta(days=SHOW_DAYS))
        .order_by(DemandEvent.created_at.desc())
        .limit(MAX_EVENTS)
    )
    if product_id is not None:
        query = query.where(DemandEvent.product_id == product_id)
    if not include_acknowledged:
        query = query.where(DemandEvent.acknowledged_at.is_(None))
    return [
        DemandEventOut(
            id=e.id, product_id=e.product_id, product_name=name, kind=e.kind, headline=e.headline, details=e.details or {},
            created_at=e.created_at, acknowledged=e.acknowledged_at is not None,
        )
        for e, name in (await db.execute(query)).all()
    ]


@router.post("/{event_id}/acknowledge", status_code=status.HTTP_204_NO_CONTENT)
async def acknowledge_demand_event(
    event_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> None:
    event = await db.get(DemandEvent, event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    if event.acknowledged_at is None:
        event.acknowledged_at = datetime.now(timezone.utc)
        await db.commit()
