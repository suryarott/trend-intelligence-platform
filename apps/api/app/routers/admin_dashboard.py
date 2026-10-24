"""§27.18 Admin Dashboard — "Active clients: 34 | Trends tracked: 812 |
Jobs failing: 1! | Avg score latency | Chart: signal volume last 7d".

Every table this reads (organizations, trends, raw_signals, job_runs) is
either platform-wide (no RLS at all) or, for `organizations`, has no
organization_id of its own to be RLS'd by — so this router uses the
ordinary get_db() session, no app_admin bypass needed (unlike
admin_organizations.py's per-org product counts). Still gated by
require_role — an org's own row count isn't RLS-protected, but it's still
not something every signed-in client should be able to query.
"""

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import JobRun, Organization, RawSignal, Trend

router = APIRouter(prefix="/admin", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")


class SignalVolumeDay(BaseModel):
    day: str
    count: int


class AdminOverviewResponse(BaseModel):
    active_clients: int
    trends_tracked: int
    trends_multi_source: int  # of them, backed by 2+ distinct sources: the pilot's "enough trends" check (improvement plan item 5)
    jobs_failing: int
    avg_score_latency_seconds: float | None
    signal_volume_last_7d: list[SignalVolumeDay]


@router.get("/overview", response_model=AdminOverviewResponse)
async def get_admin_overview(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AdminOverviewResponse:
    active_clients = await db.scalar(
        select(func.count()).select_from(Organization).where(Organization.status == "active")
    )
    trends_tracked = await db.scalar(select(func.count()).select_from(Trend).where(Trend.status != "merged"))
    trends_multi_source = await db.scalar(select(func.count()).select_from(Trend).where(Trend.status != "merged", Trend.source_count >= 2))

    # "Jobs failing" — distinct job names whose MOST RECENT run failed, not
    # a raw count of failed rows (a job that failed once yesterday and
    # succeeded since shouldn't still read as failing today).
    latest_per_job = (
        select(JobRun.job_name, func.max(JobRun.started_at).label("latest"))
        .group_by(JobRun.job_name)
        .subquery()
    )
    jobs_failing = await db.scalar(
        select(func.count())
        .select_from(JobRun)
        .join(
            latest_per_job,
            (JobRun.job_name == latest_per_job.c.job_name) & (JobRun.started_at == latest_per_job.c.latest),
        )
        .where(JobRun.status == "failed")
    )

    since = datetime.now(timezone.utc) - timedelta(hours=24)
    avg_latency = await db.scalar(
        select(func.avg(JobRun.duration_seconds)).where(
            JobRun.job_name.in_(("score_trend_relevance", "score_opportunities")),
            JobRun.started_at >= since,
            JobRun.status == "ok",
        )
    )

    volume_rows = (
        await db.execute(
            select(func.date(RawSignal.ingested_at).label("day"), func.count())
            .where(RawSignal.ingested_at >= since - timedelta(days=6))
            .group_by(func.date(RawSignal.ingested_at))
            .order_by(func.date(RawSignal.ingested_at))
        )
    ).all()

    return AdminOverviewResponse(
        active_clients=active_clients or 0,
        trends_tracked=trends_tracked or 0,
        trends_multi_source=trends_multi_source or 0,
        jobs_failing=jobs_failing or 0,
        avg_score_latency_seconds=float(avg_latency) if avg_latency is not None else None,
        signal_volume_last_7d=[SignalVolumeDay(day=str(day), count=count) for day, count in volume_rows],
    )
