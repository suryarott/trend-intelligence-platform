"""§26/§27.14 Reports — client-facing schedule + past-reports list.
Tenant-scoped (RLS via organization_id — app/models.py's module
docstring), so every query here is implicitly narrowed to the caller's
own org, same as products.py/opportunities.py.
"""

import hashlib
from datetime import datetime, timezone
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.crypto import EncryptionNotConfiguredError, encrypt
from app.db import get_db
from app.rate_limit import limiter
from app.digest_delivery import deliver_one
from app.models import DigestDestination, GeneratedReport, ScheduledReport
from app.slack import slack_hint, slack_url_problem
from app.tasks.reports import current_brief, generate_report_now
from app.webhook_safety import webhook_url_problem
from app.whatsapp import normalize_phone, phone_hint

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
    channel_status: list[dict] | None = None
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
        channel_status=r.channel_status,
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


# --- chat destinations for the weekly brief (migration 0102) -------------------------------------------------------------

# Each "Send test" posts to a team channel or pays for a WhatsApp message, so it is limited per caller.
TEST_SEND_LIMIT = "5/hour"
MAX_DESTINATIONS_PER_KIND = 5  # [ASSUMPTION] a few team channels; WhatsApp is one number per user, their own (migration 0112)
WHATSAPP_CONSENT_NEEDED = "Tick the box to agree to get the weekly brief on WhatsApp at this number."


class DestinationRequest(BaseModel):
    kind: Literal["slack", "whatsapp"]
    target: str = Field(min_length=1, max_length=500)  # a Slack webhook URL or a phone number
    consent: bool = False  # WhatsApp: the user agrees to get the brief at their own number


class DestinationResponse(BaseModel):
    id: uuid.UUID
    kind: str
    hint: str
    created_at: str
    mine: bool  # a WhatsApp number of the signed-in user's own


class DeliveryOutcome(BaseModel):
    kind: str
    hint: str
    status: str
    error: str | None


def _destination_response(d: DigestDestination, current_user: CurrentUser) -> DestinationResponse:
    return DestinationResponse(id=d.id, kind=d.kind, hint=d.target_hint, created_at=d.created_at.isoformat(), mine=d.user_id == current_user.user_id)


def _may_manage(d_kind: str, current_user: CurrentUser) -> None:
    """Slack channels are the organization's: editors manage them. A WhatsApp number is its owner's: anyone may add their own."""
    if d_kind == "slack" and current_user.role not in CLIENT_EDITOR_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an admin or manager can change the Slack channels.")


async def _normalized_target(kind: str, raw: str) -> str:
    """The target as it will be stored and sent to, or 422 with the reason the client can act on."""
    if kind == "whatsapp":
        try:
            return normalize_phone(raw)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    url = raw.strip()
    problem = slack_url_problem(url) or await webhook_url_problem(url)
    if problem:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)
    return url


def _fingerprint(kind: str, target: str) -> str:
    return hashlib.sha256(f"{kind}:{target}".encode()).hexdigest()


def _hint(kind: str, target: str) -> str:
    return phone_hint(target) if kind == "whatsapp" else slack_hint(target)


async def _refuse_duplicate_or_too_many(db: AsyncSession, kind: str, fingerprint: str) -> None:
    same = await db.scalar(select(DigestDestination.id).where(DigestDestination.kind == kind, DigestDestination.target_fingerprint == fingerprint))
    if same is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That destination is already added.")
    if kind == "whatsapp":
        return  # one per user, checked by the caller
    count = await db.scalar(select(func.count()).select_from(DigestDestination).where(DigestDestination.kind == kind))
    if count >= MAX_DESTINATIONS_PER_KIND:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"You can add up to {MAX_DESTINATIONS_PER_KIND} of these.")


def _encrypted(target: str) -> str:
    try:
        return encrypt(target)
    except EncryptionNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Saving destinations is not set up on this server yet.") from exc


async def _destination_or_404(db: AsyncSession, destination_id: uuid.UUID, current_user: CurrentUser) -> DigestDestination:
    """A Slack channel of the organization (editors only), or the signed-in user's own WhatsApp number; anyone else's is not found."""
    destination = await db.get(DigestDestination, destination_id)
    if destination is None or (destination.kind == "whatsapp" and destination.user_id != current_user.user_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Destination not found")
    _may_manage(destination.kind, current_user)
    return destination


@router.get("/destinations", response_model=list[DestinationResponse])
async def list_destinations(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[DestinationResponse]:
    # Colleagues' WhatsApp numbers are theirs alone: not listed, even masked.
    mine_or_shared = or_(DigestDestination.kind != "whatsapp", DigestDestination.user_id == current_user.user_id)
    rows = (await db.execute(select(DigestDestination).where(mine_or_shared).order_by(DigestDestination.created_at))).scalars().all()
    return [_destination_response(d, current_user) for d in rows]


@router.post("/destinations", response_model=DestinationResponse, status_code=status.HTTP_201_CREATED)
async def add_destination(
    payload: DestinationRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DestinationResponse:
    """A Slack webhook (editors) or the signed-in user's own WhatsApp number, with their consent, that the weekly brief also goes
    to. Stored encrypted; only the masked hint is ever returned."""
    _may_manage(payload.kind, current_user)
    whatsapp = payload.kind == "whatsapp"
    if whatsapp and not payload.consent:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=WHATSAPP_CONSENT_NEEDED)
    if whatsapp and await db.scalar(select(DigestDestination.id).where(DigestDestination.kind == "whatsapp", DigestDestination.user_id == current_user.user_id)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="You already get the brief on WhatsApp: remove that number first.")
    target = await _normalized_target(payload.kind, payload.target)
    fingerprint = _fingerprint(payload.kind, target)
    await _refuse_duplicate_or_too_many(db, payload.kind, fingerprint)
    destination = DigestDestination(
        organization_id=current_user.organization_id,
        kind=payload.kind,
        target_encrypted=_encrypted(target),
        target_hint=_hint(payload.kind, target),
        target_fingerprint=fingerprint,
        user_id=current_user.user_id if whatsapp else None,
        opted_in_at=datetime.now(timezone.utc) if whatsapp else None,
    )
    db.add(destination)
    await db.flush()
    await db.refresh(destination)  # created_at, before commit: RLS + SET LOCAL end with the transaction (app/db.py)
    response = _destination_response(destination, current_user)
    await db.commit()
    return response


@router.delete("/destinations/{destination_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_destination(
    destination_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await db.delete(await _destination_or_404(db, destination_id, current_user))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/destinations/{destination_id}/test", response_model=DeliveryOutcome)
@limiter.limit(TEST_SEND_LIMIT)
async def test_destination(
    request: Request,
    destination_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeliveryOutcome:
    """Sends this week's brief, as it stands now, to one destination; the outcome (with the channel's reason) is the answer."""
    destination = await _destination_or_404(db, destination_id, current_user)
    return DeliveryOutcome(**await deliver_one(destination, await current_brief(current_user.organization_id)))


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
