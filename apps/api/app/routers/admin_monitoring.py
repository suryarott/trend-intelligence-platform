"""§27.23 Admin Monitoring — "Job | Last Run | Status | Duration |
Actions", "[Retry][Logs]", "ERROR panel: stack trace excerpt". Reads
job_runs (platform-wide, app/models.py's module docstring — written by
app/jobs.py::track_job(), wrapped around each task in app/tasks/*.py).

Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — apps/forecasting-engine's
own jobs (category_popularity_rollup, demand_signal_computation,
forecast_outcomes_tracking, and later product_keyword_refresh) write into
this same job_runs table via their own near-duplicate track_job()
(apps/forecasting-engine/app/jobs/__init__.py), so list_job_statuses/
list_error_logs below already show them with zero changes — only Retry
needed new dispatch logic, since those tasks live in a separate Celery
app/process (see _FORECASTING_RETRY_DISPATCH below).

product_keyword_refresh (added after Sprint 14) is the standalone
DataForSEO keyword-refresh job this docstring used to say didn't exist —
it now does: one batched search-volume lookup for every product name
platform-wide, run before category_popularity/demand_signal each week so
their own keyword lookups hit a warm cache.
"""

import uuid
from datetime import datetime, timedelta, timezone

from celery import Celery
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.config import settings
from app.batch_schedule import SCHEDULE
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_db
from app.models import AuditLog, JobRun, MerchantSearchPrice
from app.tasks.alerts import evaluate_alerts_task
from app.tasks.client_graph import rebuild_all_client_graphs_task
from app.tasks.detection import (
    classify_trends_task,
    dedup_trends_task,
    detect_trends_task,
    ingest_seed_signals_task,
)
from app.tasks.lifecycle import compute_lifecycle_task
from app.tasks.mapping import map_products_to_trends_task
from app.tasks.opportunity import score_opportunities_task
from app.tasks.relevance import score_trend_relevance_task
from app.tasks.reports import send_scheduled_reports_task
from app.tasks.sources import source_health_check_task

router = APIRouter(prefix="/admin/jobs", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")

# One entrypoint per job_name track_job() actually records — see each
# task module's @track_job(...) call for the canonical list.
_RETRY_DISPATCH = {
    "ingest_signals": ingest_seed_signals_task,
    "detect_trends": detect_trends_task,
    "classify_trends": classify_trends_task,
    "dedup_trends": dedup_trends_task,
    "compute_lifecycle": compute_lifecycle_task,
    "build_client_graph": rebuild_all_client_graphs_task,
    "map_products_to_trends": map_products_to_trends_task,
    "score_trend_relevance": score_trend_relevance_task,
    "score_opportunities": score_opportunities_task,
    "evaluate_alerts": evaluate_alerts_task,
    "send_scheduled_reports": send_scheduled_reports_task,
    "source_health_check": source_health_check_task,
}

# Sprint 14 — apps/forecasting-engine's three jobs write into this SAME
# job_runs table (migration 0028), so list_job_statuses/list_error_logs
# below need no changes to show them. Retry is the one place that does:
# those Celery tasks live in a separate process/Celery app on a different
# Redis database index (2, not this service's 0 — infra/docker-compose.yml,
# apps/forecasting-engine/app/config.py), so they can't be imported as
# Python objects into _RETRY_DISPATCH above the way this service's own
# tasks are. send_task() by name against that broker is the generic
# equivalent of calling .delay() on an imported task object.
_FORECASTING_BROKER = "redis://redis:6379/2"
_forecasting_dispatch_app = Celery("admin_monitoring_forecasting_dispatch", broker=_FORECASTING_BROKER, backend=_FORECASTING_BROKER)
_FORECASTING_RETRY_DISPATCH = {
    "category_popularity_rollup": "app.tasks.run_category_popularity",
    "demand_signal_computation": "app.tasks.run_demand_signal",
    "forecast_outcomes_tracking": "app.tasks.run_forecast_outcomes",
    "product_keyword_refresh": "app.tasks.run_product_keyword_refresh",
}


# Collector runs (apps/ingestion-engine, app/job_runs.py) — a third Celery
# app, Redis database 1, so Retry reaches it the same way.
_INGESTION_BROKER = "redis://redis:6379/1"
_ingestion_dispatch_app = Celery("admin_monitoring_ingestion_dispatch", broker=_INGESTION_BROKER, backend=_INGESTION_BROKER)
_INGESTION_RETRY_DISPATCH = {
    f"collect_{name}": f"app.tasks.run_{name}"
    for name in ("google_trends", "dataforseo_keywords", "apify_social")
}


class JobStatusResponse(BaseModel):
    job_name: str
    last_run_id: uuid.UUID | None
    started_at: str | None
    finished_at: str | None
    status: str | None
    duration_seconds: float | None
    expected: str | None = None  # how often it should run, from app/batch_schedule.py ("every 6 hours"); None for jobs started on demand
    overdue: bool = False  # it has not started for longer than that allows (the same rule as the "did not run" alert)


class LogEntryResponse(BaseModel):
    id: uuid.UUID
    job_name: str
    started_at: str
    error_message: str | None


@router.get("", response_model=list[JobStatusResponse])
async def list_job_statuses(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[JobStatusResponse]:
    """One row per job_name track_job() has ever recorded, showing its
    MOST RECENT run — jobs that have never run at all (e.g. right after a
    fresh deploy, before Celery beat's first tick) simply don't appear,
    rather than showing a fake 'never run' placeholder row.
    """
    latest_per_job = (
        select(JobRun.job_name, func.max(JobRun.started_at).label("latest")).group_by(JobRun.job_name).subquery()
    )
    rows = (
        await db.execute(
            select(JobRun).join(
                latest_per_job,
                (JobRun.job_name == latest_per_job.c.job_name) & (JobRun.started_at == latest_per_job.c.latest),
            )
        )
    ).scalars().all()
    now = datetime.now(timezone.utc)
    return [
        JobStatusResponse(
            job_name=r.job_name,
            last_run_id=r.id,
            started_at=r.started_at.isoformat(),
            finished_at=r.finished_at.isoformat() if r.finished_at else None,
            status=r.status,
            duration_seconds=r.duration_seconds,
            expected=SCHEDULE[r.job_name].every if r.job_name in SCHEDULE else None,
            overdue=r.job_name in SCHEDULE and (now - r.started_at).total_seconds() / 3600 > SCHEDULE[r.job_name].alert_after_hours,
        )
        for r in rows
    ]


class PriceDataResponse(BaseModel):
    enabled: bool  # the competitor pricing kill switch
    searches_today: int
    daily_cap: int
    searches_7d: int
    phrases_7d: int  # different phrases and markets searched
    failed_7d: int
    cost_7d_usd: float


@router.get("/price-data", response_model=PriceDataResponse)
async def price_data_spend(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> PriceDataResponse:
    """What competitor price data cost: Google Shopping searches through DataForSEO ($0.002 each), shared by every client that
    follows the same phrase. The tile on Admin -> Monitoring."""
    now = datetime.now(timezone.utc)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week = MerchantSearchPrice.created_at >= now - timedelta(days=7)
    searches_today = await db.scalar(select(func.count()).select_from(MerchantSearchPrice).where(MerchantSearchPrice.created_at >= today))
    searches_7d, phrases_7d, failed_7d, cost_7d = (
        await db.execute(
            select(
                func.count(), func.count(func.distinct(func.concat(MerchantSearchPrice.keyword, "|", MerchantSearchPrice.location_code))),
                func.count().filter(MerchantSearchPrice.status == "failed"), func.coalesce(func.sum(MerchantSearchPrice.cost_usd), 0),
            ).where(week)
        )
    ).one()
    return PriceDataResponse(
        enabled=settings.competitor_pricing_enabled, searches_today=searches_today or 0, daily_cap=settings.price_checks_per_day,
        searches_7d=searches_7d, phrases_7d=phrases_7d, failed_7d=failed_7d, cost_7d_usd=round(float(cost_7d), 4),
    )


@router.get("/logs", response_model=list[LogEntryResponse])
async def list_error_logs(
    limit: int = 20,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[LogEntryResponse]:
    rows = (
        (
            await db.execute(
                select(JobRun).where(JobRun.status == "failed").order_by(JobRun.started_at.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        LogEntryResponse(id=r.id, job_name=r.job_name, started_at=r.started_at.isoformat(), error_message=r.error_message)
        for r in rows
    ]


@router.post("/{job_name}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_job(
    job_name: str,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    task = _RETRY_DISPATCH.get(job_name)
    forecasting_task_name = _FORECASTING_RETRY_DISPATCH.get(job_name)
    ingestion_task_name = _INGESTION_RETRY_DISPATCH.get(job_name)
    if task is None and forecasting_task_name is None and ingestion_task_name is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Unknown job '{job_name}'")
    await write_audit_log(db, current_user.user_id, action="job.retry", entity_type="job_runs", details={"job_name": job_name})
    await db.commit()
    if task is not None:
        task.delay()
    elif ingestion_task_name is not None:
        _ingestion_dispatch_app.send_task(ingestion_task_name)
    else:
        _forecasting_dispatch_app.send_task(forecasting_task_name)
    return {"dispatched": job_name}


class AuditLogResponse(BaseModel):
    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    organization_id: uuid.UUID | None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    details_json: dict | None
    created_at: str


# A separate router, not another path under this file's /admin/jobs
# prefix — audit_logs isn't job-monitoring data, it just happens to live
# in the same file since both are "admin observability" surfaces and
# there's no dedicated wireframe screen (or router) for it yet.
audit_router = APIRouter(prefix="/admin/audit-logs", tags=["admin"])


@audit_router.get("", response_model=list[AuditLogResponse])
async def list_audit_logs(
    limit: int = 50,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[AuditLogResponse]:
    """§37 NFR "Audit logging" — every admin action, immutable (migration
    0015 grants app_user no UPDATE/DELETE on this table)."""
    rows = (
        (await db.execute(select(AuditLog).order_by(AuditLog.created_at.desc()).limit(limit))).scalars().all()
    )
    return [
        AuditLogResponse(
            id=r.id,
            actor_user_id=r.actor_user_id,
            organization_id=r.organization_id,
            action=r.action,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            details_json=r.details_json,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]
