"""§26/§27.14 Reports — client-facing schedule + past-reports list.
Tenant-scoped (RLS via organization_id — app/models.py's module
docstring), so every query here is implicitly narrowed to the caller's
own org, same as products.py/opportunities.py.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import GeneratedReport, ScheduledReport
from app.tasks.reports import generate_report_now

router = APIRouter(prefix="/reports", tags=["reports"])


class ScheduleResponse(BaseModel):
    id: uuid.UUID
    cadence: str
    day_of_week: int
    hour: int
    active: bool
    last_sent_at: str | None

    class Config:
        from_attributes = True


class ScheduleRequest(BaseModel):
    day_of_week: int = 0
    hour: int = 8


class GeneratedReportSummary(BaseModel):
    id: uuid.UUID
    period_start: str
    period_end: str
    format: str
    email_status: str
    generated_at: str


class GeneratedReportDetail(GeneratedReportSummary):
    content: str


def _summary(r: GeneratedReport) -> GeneratedReportSummary:
    return GeneratedReportSummary(
        id=r.id,
        period_start=r.period_start.isoformat(),
        period_end=r.period_end.isoformat(),
        format=r.format,
        email_status=r.email_status,
        generated_at=r.generated_at.isoformat(),
    )


def _detail(r: GeneratedReport) -> GeneratedReportDetail:
    return GeneratedReportDetail(**_summary(r).model_dump(), content=r.content)


class ReportsOverviewResponse(BaseModel):
    schedule: ScheduleResponse | None
    past_reports: list[GeneratedReportSummary]


def _schedule_response(s: ScheduledReport) -> ScheduleResponse:
    return ScheduleResponse(
        id=s.id,
        cadence=s.cadence,
        day_of_week=s.day_of_week,
        hour=s.hour,
        active=s.active,
        last_sent_at=s.last_sent_at.isoformat() if s.last_sent_at else None,
    )


@router.get("", response_model=ReportsOverviewResponse)
async def get_reports_overview(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReportsOverviewResponse:
    schedule = await db.scalar(select(ScheduledReport).order_by(ScheduledReport.created_at.desc()))
    past = (
        (await db.execute(select(GeneratedReport).order_by(GeneratedReport.generated_at.desc()).limit(20)))
        .scalars()
        .all()
    )
    return ReportsOverviewResponse(
        schedule=_schedule_response(schedule) if schedule else None,
        past_reports=[_summary(r) for r in past],
    )


@router.post("/schedule", response_model=ScheduleResponse, status_code=status.HTTP_201_CREATED)
async def create_or_update_schedule(
    payload: ScheduleRequest,
    # §34: "Configure alerts/reports" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ScheduleResponse:
    """§27.14 shows one schedule row per client ("Weekly Digest - Mondays
    8am") — enforced here as one ScheduledReport per org: a second call
    updates the existing row (day/hour) rather than creating a sibling,
    even though the table itself doesn't have a uniqueness constraint for
    it (a client could plausibly want two cadences later; that's a real
    product decision, not made here).
    """
    existing = await db.scalar(select(ScheduledReport).order_by(ScheduledReport.created_at.desc()))
    if existing is not None:
        existing.day_of_week = payload.day_of_week
        existing.hour = payload.hour
        existing.active = True
        await db.commit()
        return _schedule_response(existing)

    schedule = ScheduledReport(
        organization_id=current_user.organization_id,
        day_of_week=payload.day_of_week,
        hour=payload.hour,
    )
    db.add(schedule)
    await db.commit()
    return _schedule_response(schedule)


@router.put("/schedule/{schedule_id}", response_model=ScheduleResponse)
async def update_schedule(
    schedule_id: uuid.UUID,
    active: bool,
    # §34: "Configure alerts/reports" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ScheduleResponse:
    """§27.14's [Pause] — the only per-row action the wireframe shows
    besides [Edit] (handled by re-POSTing /reports/schedule above)."""
    schedule = await db.get(ScheduledReport, schedule_id)
    if schedule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Schedule not found")
    schedule.active = active
    await db.commit()
    return _schedule_response(schedule)


@router.post("/generate", response_model=GeneratedReportDetail, status_code=status.HTTP_201_CREATED)
async def generate_now(
    # §34: "Configure alerts/reports" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> GeneratedReportDetail:
    """On-demand generation, same rendering send_scheduled_reports uses —
    §27.14's "LOADING: Generating report... progress bar" state is what
    the frontend shows while this call is in flight."""
    report = await generate_report_now(current_user.organization_id)
    return _detail(report)


@router.get("/{report_id}", response_model=GeneratedReportDetail)
async def get_report(
    report_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> GeneratedReportDetail:
    report = await db.get(GeneratedReport, report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    return _detail(report)
