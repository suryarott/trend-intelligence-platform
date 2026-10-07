"""Admin → platform switches: on/off levers that take effect without a deploy (app/switches.py). The first is the
upload analysis, which spends money on paid data. Turning it off refuses NEW runs for every client (their products are
still saved and "Analyse again" says it is paused); a run already going finishes. Every change is written to the audit log."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import PlatformSwitch
from app.switches import LABELS

router = APIRouter(prefix="/admin/switches", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")


class SwitchOut(BaseModel):
    name: str
    label: str
    enabled: bool
    updated_at: datetime | None


class SwitchUpdate(BaseModel):
    enabled: bool


def _out(name: str, row: PlatformSwitch | None) -> SwitchOut:
    return SwitchOut(name=name, label=LABELS[name], enabled=True if row is None else row.enabled, updated_at=None if row is None else row.updated_at)


@router.get("", response_model=list[SwitchOut])
async def list_switches(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[SwitchOut]:
    rows = {r.name: r for r in (await db.execute(select(PlatformSwitch))).scalars()}
    return [_out(name, rows.get(name)) for name in LABELS]


@router.put("/{name}", response_model=SwitchOut)
async def set_switch(
    name: str,
    payload: SwitchUpdate,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> SwitchOut:
    if name not in LABELS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such switch")
    row = await db.get(PlatformSwitch, name)
    if row is None:  # the migration seeds it; a missing row is created rather than refused
        row = PlatformSwitch(name=name, enabled=payload.enabled)
        db.add(row)
    row.enabled, row.updated_by = payload.enabled, current_user.user_id
    row.updated_at = datetime.now(timezone.utc)
    await write_audit_log(
        db, current_user.user_id, action=f"switch.{'on' if payload.enabled else 'off'}", entity_type="platform_switch",
        entity_id=None, details={"name": name},
    )
    await db.commit()
    return _out(name, row)
