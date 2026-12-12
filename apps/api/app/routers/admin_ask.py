"""Ask for platform admins (docs/RAG_PLAN.md, "After launch"): GET /admin/ask.

Across every client of this market (each market has its own database), for the last N days: how many questions, by status; the
refusal rate (not_enough_data + no_answer, of all questions); the thumbs-down rate (of the answers clients rated); p95 latency;
and the 50 newest questions with the client, status, rating and answer.

Cross-tenant, so it reads through get_admin_db() (app_admin, BYPASSRLS, SELECT-only; migration 0119 grants it ask_logs).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db
from app.models import AskLog, Organization

router = APIRouter(prefix="/admin/ask", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
RECENT = 50
REFUSALS = ("not_enough_data", "no_answer")


class AdminAskQuestion(BaseModel):
    created_at: datetime
    organization_name: str
    question: str
    status: str
    helpful: bool | None
    latency_ms: int
    answer: str | None  # the cited sentences joined; None when there was no answer


class AdminAskReport(BaseModel):
    window_days: int
    questions: int
    answered: int
    not_enough_data: int
    no_answer: int
    limit_reached: int
    unavailable: int
    refusal_rate: float | None  # None when there were no questions
    rated: int
    thumbs_down: int
    thumbs_down_rate: float | None  # None when nothing was rated
    p95_latency_ms: int | None
    recent: list[AdminAskQuestion]


@router.get("", response_model=AdminAskReport)
async def get_admin_ask(
    days: int = Query(7, ge=1, le=365, description="Window: questions asked in the last N days"),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> AdminAskReport:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    in_window = AskLog.created_at >= since
    by_status = dict((await admin_db.execute(select(AskLog.status, func.count()).where(in_window).group_by(AskLog.status))).all())
    rated, down, p95 = (await admin_db.execute(
        select(func.count(AskLog.helpful), func.count().filter(AskLog.helpful.is_(False)),
               func.percentile_disc(0.95).within_group(AskLog.latency_ms)).where(in_window))).one()
    rows = (await admin_db.execute(
        select(AskLog, Organization.name).join(Organization, Organization.id == AskLog.organization_id)
        .where(in_window).order_by(AskLog.created_at.desc()).limit(RECENT))).all()

    questions = sum(by_status.values())
    return AdminAskReport(
        window_days=days, questions=questions, **{s: by_status.get(s, 0) for s in
                                                  ("answered", "not_enough_data", "no_answer", "limit_reached", "unavailable")},
        refusal_rate=sum(by_status.get(s, 0) for s in REFUSALS) / questions if questions else None,
        rated=rated, thumbs_down=down, thumbs_down_rate=down / rated if rated else None, p95_latency_ms=p95,
        recent=[AdminAskQuestion(created_at=log.created_at, organization_name=name, question=log.question, status=log.status,
                                 helpful=log.helpful, latency_ms=log.latency_ms,
                                 answer=" ".join(s["text"] for s in log.answer) or None) for log, name in rows],
    )
