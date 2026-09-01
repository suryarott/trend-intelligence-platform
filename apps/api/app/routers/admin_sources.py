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
from app.models import TrendSource

router = APIRouter(prefix="/admin/sources", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
# Only these two sources are genuinely live — toggling google_trends/reddit
# here would be cosmetic (they stay gated by their own env flags, a real
# ToS/licensing question, not administrator preference — see TrendSource's
# docstring). PUT rejects a toggle attempt on either with a clear reason
# rather than silently accepting a change that wouldn't do anything.
_TOGGLEABLE = {SOURCE_EDITORIAL, SOURCE_INDUSTRY_NEWSLETTER}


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
            detail=f"{source.name} is gated by settings.*_connector_enabled (a ToS/licensing question), "
            "not toggleable here — see TrendSource's module docstring",
        )
    source.enabled = payload.enabled
    # Both toggleable sources are real, deterministic, in-process data
    # (app/tasks/sources.py's honesty note) — re-enabling can report 'UP'
    # immediately rather than showing a stale 'DISABLED' badge until the
    # next source_health_check tick.
    source.status = "DISABLED" if not payload.enabled else "UP"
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
            detail=f"{source.name} has no real client wired yet — retrying wouldn't do anything (see TrendSource docstring)",
        )
    source.enabled = True
    source.consecutive_failures = 0
    source.status = "UP"
    await write_audit_log(
        db, current_user.user_id, action="source.retry", entity_type="trend_source", entity_id=source.id,
        details={"name": source.name},
    )
    await db.commit()
    return _to_response(source)
