"""Admin -> Monitoring alerts: what the platform admins are told about the batch jobs (app/batch_alerts.py, app/tasks/batch_alerts.py).

Open alerts are the ones nobody has acknowledged and the job has not since fixed itself. Recent are the last 7 days of the rest, including the
daily summaries. Acknowledging only hides an alert from the open list (and is audited); it never stops the next alert about a NEW problem.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import AdminAlert

router = APIRouter(prefix="/admin/alerts", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
RECENT_DAYS = 7
RECENT_LIMIT = 40


class AlertOut(BaseModel):
    id: uuid.UUID
    kind: str  # job_failed | job_missed | paid_skipped | daily_summary
    job_name: str | None
    message: str
    count: int
    first_seen_at: datetime
    last_seen_at: datetime
    emailed: bool
    state: str  # open | acknowledged | resolved | info
    details: dict | None


class AlertsOut(BaseModel):
    open: list[AlertOut]
    recent: list[AlertOut]


def _state(a: AdminAlert) -> str:
    if a.kind == "daily_summary":
        return "info"
    return "resolved" if a.resolved_at else "acknowledged" if a.acknowledged_at else "open"


def _out(a: AdminAlert) -> AlertOut:
    return AlertOut(id=a.id, kind=a.kind, job_name=a.job_name, message=a.message, count=a.count, first_seen_at=a.first_seen_at,
                    last_seen_at=a.last_seen_at, emailed=a.emailed_at is not None, state=_state(a), details=a.details)


def _is_open(a: AdminAlert) -> bool:
    return a.kind != "daily_summary" and a.acknowledged_at is None and a.resolved_at is None


@router.get("", response_model=AlertsOut)
async def list_alerts(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AlertsOut:
    since = datetime.now(timezone.utc) - timedelta(days=RECENT_DAYS)
    rows = (await db.execute(select(AdminAlert).where(AdminAlert.first_seen_at >= since).order_by(AdminAlert.last_seen_at.desc()))).scalars().all()
    open_rows = (await db.execute(
        select(AdminAlert).where(AdminAlert.kind != "daily_summary", AdminAlert.acknowledged_at.is_(None), AdminAlert.resolved_at.is_(None)).order_by(AdminAlert.last_seen_at.desc())
    )).scalars().all()  # all of them, however old: an open alert does not expire
    return AlertsOut(open=[_out(a) for a in open_rows], recent=[_out(a) for a in rows if not _is_open(a)][:RECENT_LIMIT])


@router.post("/{alert_id}/acknowledge", response_model=AlertOut)
async def acknowledge(
    alert_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AlertOut:
    alert = await db.get(AdminAlert, alert_id)
    if alert is None or alert.kind == "daily_summary":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Alert not found")
    if alert.acknowledged_at is None:
        alert.acknowledged_at, alert.acknowledged_by = datetime.now(timezone.utc), current_user.user_id
        await write_audit_log(db, current_user.user_id, action="alert.acknowledge", entity_type="admin_alert", entity_id=alert.id, details={"job": alert.job_name, "kind": alert.kind})
        await db.commit()
    return _out(alert)


@router.post("/acknowledge-all")
async def acknowledge_all(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    now = datetime.now(timezone.utc)
    result = await db.execute(
        update(AdminAlert).where(AdminAlert.kind != "daily_summary", AdminAlert.acknowledged_at.is_(None), AdminAlert.resolved_at.is_(None))
        .values(acknowledged_at=now, acknowledged_by=current_user.user_id)
    )
    await write_audit_log(db, current_user.user_id, action="alert.acknowledge_all", entity_type="admin_alert", details={"count": result.rowcount})
    await db.commit()
    return {"acknowledged": result.rowcount}
