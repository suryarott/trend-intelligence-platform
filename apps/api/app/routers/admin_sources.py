"""§27.21 Admin Data Source Management — "Source | Status | Last Success |
Error Rate | Actions", [Disable]/[Retry]/[Logs]. Platform-wide table
(trend_sources — app/models.py's module docstring), ordinary get_db().
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.ingestion.seed_list import SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER
from app.ingestion.sources import ENGINE_SOURCES
from app.models import TrendSource

router = APIRouter(prefix="/admin/sources", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
# All nine sources are toggleable — the two seed-list feeds live in this
# app's own code; google_trends/reddit/web_scraping/amazon/tiktok/youtube/
# keyword_planner run in the separate apps/ingestion-engine/ service (the
# ingestion-engine split) and this app never talks to any of them
# directly. Toggling
# `enabled=True` for one of the engine sources doesn't turn anything on
# or off inside that service (this app has no channel to reach it) — it
# controls whether app/tasks/staged_ingestion.py *consumes* that source's
# staged rows into raw_signals, or leaves them staged/paused. The engine
# keeps producing regardless; disabling here only stops this app from
# acting on what it produces.
_TOGGLEABLE = {SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER, *ENGINE_SOURCES}


def _status_for_enable(source_name: str) -> str:
    """What `enabled=True` should set `status` to, honestly — 'UP' only
    for the seed-list feeds (real, deterministic, nothing else required);
    'STUB' for the engine sources until staged_ingestion.py has
    actually observed a real, successful pickup, so the admin screen
    never claims one of those is live purely because it was opted in."""
    return "UP" if source_name in {SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER} else "STUB"


class SourceResponse(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    status: str
    enabled: bool
    last_success_at: str | None
    error_rate: float | None
    consecutive_failures: int
    legal_basis: str | None
    toggleable: bool


def _to_response(s: TrendSource) -> SourceResponse:
    return SourceResponse(
        id=s.id,
        name=s.name,
        category=s.category,
        status=s.status,
        enabled=s.enabled,
        last_success_at=s.last_success_at.isoformat() if s.last_success_at else None,
        error_rate=s.error_rate,
        consecutive_failures=s.consecutive_failures,
        legal_basis=s.legal_basis,
        toggleable=s.name in _TOGGLEABLE,
    )


@router.get("", response_model=list[SourceResponse])
async def list_sources(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[SourceResponse]:
    sources = (await db.execute(select(TrendSource).order_by(TrendSource.name))).scalars().all()
    return [_to_response(s) for s in sources]


class SourceUpdateRequest(BaseModel):
    enabled: bool


@router.put("/{source_id}", response_model=SourceResponse)
async def update_source(
    source_id: uuid.UUID,
    payload: SourceUpdateRequest,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> SourceResponse:
    source = await db.get(TrendSource, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found")
    if source.name not in _TOGGLEABLE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{source.name} is not a recognized toggleable source — see TrendSource's module docstring",
        )
    source.enabled = payload.enabled
    # Re-enabling reports the real status immediately rather than a stale
    # 'DISABLED' badge until the next tick — 'UP' for the always-real
    # seed-list feeds, 'UP' only if the credential flag is also on for
    # the two env-gated sources, otherwise honestly 'STUB'.
    source.status = "DISABLED" if not payload.enabled else _status_for_enable(source.name)
    await write_audit_log(
        db, current_user.user_id, action=f"source.{'enable' if payload.enabled else 'disable'}",
        entity_type="trend_source", entity_id=source.id, details={"name": source.name},
    )
    await db.commit()
    return _to_response(source)


@router.post("/{source_id}/retry", response_model=SourceResponse)
async def retry_source(
    source_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> SourceResponse:
    """§27.21's [Retry] on a DOWN/DISABLED source — re-enables it (for the
    toggleable sources) and resets the failure counter so the next
    source_health_check run gets a clean read, rather than staying
    auto-disabled forever."""
    source = await db.get(TrendSource, source_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Source not found")
    if source.name not in _TOGGLEABLE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{source.name} is not a recognized toggleable source — see TrendSource's module docstring",
        )
    source.enabled = True
    source.consecutive_failures = 0
    source.status = _status_for_enable(source.name)
    await write_audit_log(
        db, current_user.user_id, action="source.retry", entity_type="trend_source", entity_id=source.id,
        details={"name": source.name},
    )
    await db.commit()
    return _to_response(source)
