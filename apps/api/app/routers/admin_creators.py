"""Admin -> Creators: the e-commerce creators whose newest posts are read every week (migration 0071, apps/ingestion-engine
app/connectors/creator_tracking.py). The discovery run adds candidates as `pending`; an admin approves or rejects them, or adds an account
by hand (approved at once). Only approved creators are tracked. Every change is written to the audit log."""

import re
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import TrackedCreator

router = APIRouter(prefix="/admin/creators", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
Platform = Literal["TikTok", "Instagram", "YouTube"]
Status = Literal["pending", "approved", "rejected"]

# A profile address or a bare handle, per platform -> the handle. YouTube takes @handles only: channel ids are case-sensitive and the
# handle is stored lower case.
_PATTERNS = {
    "TikTok": re.compile(r"^(?:https?://(?:www\.|m\.)?tiktok\.com/)?@?([a-z0-9._]{2,24})/?(?:\?.*)?$", re.I),
    "Instagram": re.compile(r"^(?:https?://(?:www\.)?instagram\.com/)?@?([a-z0-9._]{1,30})/?(?:\?.*)?$", re.I),
    "YouTube": re.compile(r"^(?:https?://(?:www\.|m\.)?youtube\.com/)?@([a-z0-9._-]{3,30})/?(?:\?.*)?$", re.I),
}
_PROFILE_URL = {"TikTok": "https://www.tiktok.com/@{}", "Instagram": "https://www.instagram.com/{}/", "YouTube": "https://www.youtube.com/@{}"}


def parse_handle(platform: str, profile: str) -> str | None:
    found = _PATTERNS[platform].match(profile.strip())
    return found.group(1).lower() if found else None


class CreatorOut(BaseModel):
    id: str
    platform: str
    handle: str
    name: str
    followers: int | None
    profile_url: str
    selling_signals: list[str]
    status: str
    source: str
    added_at: datetime
    last_tracked_on: str | None


class CreatorsOut(BaseModel):
    counts: dict[str, int]  # status -> creators
    creators: list[CreatorOut]


class CreatorAdd(BaseModel):
    platform: Platform
    profile: str = Field(min_length=1, max_length=300)  # a profile address, or the handle
    name: str | None = Field(default=None, max_length=200)


class CreatorUpdate(BaseModel):
    status: Status


def _out(c: TrackedCreator) -> CreatorOut:
    return CreatorOut(
        id=str(c.id), platform=c.platform, handle=c.handle, name=c.name, followers=c.followers, profile_url=c.profile_url,
        selling_signals=list(c.selling_signals or []), status=c.status, source=c.source, added_at=c.added_at,
        last_tracked_on=c.last_tracked_on.isoformat() if c.last_tracked_on else None,
    )


@router.get("", response_model=CreatorsOut)
async def list_creators(
    status_: Status | None = Query(None, alias="status"),
    platform: Platform | None = None,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> CreatorsOut:
    query = select(TrackedCreator)
    if status_:
        query = query.where(TrackedCreator.status == status_)
    if platform:
        query = query.where(TrackedCreator.platform == platform)
    rows = (await db.execute(query.order_by(TrackedCreator.platform, TrackedCreator.followers.desc().nulls_last(), TrackedCreator.handle))).scalars().all()
    counts = dict((await db.execute(select(TrackedCreator.status, func.count()).group_by(TrackedCreator.status))).all())
    return CreatorsOut(counts={s: counts.get(s, 0) for s in ("pending", "approved", "rejected")}, creators=[_out(c) for c in rows])


@router.post("", response_model=CreatorOut, status_code=status.HTTP_201_CREATED)
async def add_creator(
    payload: CreatorAdd,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> CreatorOut:
    handle = parse_handle(payload.platform, payload.profile)
    if handle is None:
        example = "https://www.youtube.com/@channel" if payload.platform == "YouTube" else f"{_PROFILE_URL[payload.platform].format('name')} or the handle"
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Enter a {payload.platform} profile address ({example}).")
    row = await db.scalar(select(TrackedCreator).where(TrackedCreator.platform == payload.platform, TrackedCreator.handle == handle))
    if row is None:
        row = TrackedCreator(platform=payload.platform, handle=handle, name=(payload.name or "").strip() or handle,
                             profile_url=_PROFILE_URL[payload.platform].format(handle), status="approved", source="admin")
        db.add(row)
    else:  # already known (found by discovery, or added before): adding it again approves it
        row.status, row.updated_at = "approved", datetime.now(timezone.utc)
    await db.flush()
    await write_audit_log(db, current_user.user_id, action="creator.add", entity_type="tracked_creator", entity_id=row.id,
                          details={"platform": row.platform, "handle": handle})
    await db.commit()
    await db.refresh(row)
    return _out(row)


@router.patch("/{creator_id}", response_model=CreatorOut)
async def set_status(
    creator_id: uuid.UUID,
    payload: CreatorUpdate,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> CreatorOut:
    row = await db.get(TrackedCreator, creator_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such creator")
    row.status, row.updated_at = payload.status, datetime.now(timezone.utc)
    await write_audit_log(db, current_user.user_id, action=f"creator.{payload.status}", entity_type="tracked_creator", entity_id=row.id,
                          details={"platform": row.platform, "handle": row.handle})
    await db.commit()
    await db.refresh(row)
    return _out(row)
