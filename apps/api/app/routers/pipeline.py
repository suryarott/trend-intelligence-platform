"""The analysis that runs when a client uploads their products (app/pipeline.py): its progress, a way to run it again, and what
it found for each product (app/insights.py). Tenant-scoped by row-level security."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.config import settings
from app.db import get_db
from app.insights import build_insights
from app.models import OnboardingRun, Organization
from app.pipeline import RunRefused, analysis_paused, create_run, is_stale

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


class RunOut(BaseModel):
    id: uuid.UUID
    trigger: str
    status: str  # running | completed | failed
    steps: list[dict]
    product_count: int
    budget_usd: float
    spent_usd: float
    created_at: datetime
    finished_at: datetime | None
    error: str | None


def _out(run: OnboardingRun) -> RunOut:
    status_, error = run.status, run.error
    if is_stale(run):
        status_, error = "failed", "The analysis was interrupted."  # shown as such without waiting for the next run to clean it up
    return RunOut(
        id=run.id, trigger=run.trigger, status=status_, steps=run.steps or [], product_count=run.product_count,
        budget_usd=float(run.budget_usd), spent_usd=float(run.spent_usd), created_at=run.created_at, finished_at=run.finished_at, error=error,
    )


@router.get("/latest", response_model=RunOut | None)
async def latest_run(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RunOut | None:
    """The most recent analysis, or null when there has not been one."""
    run = await db.scalar(select(OnboardingRun).order_by(OnboardingRun.created_at.desc()).limit(1))
    return None if run is None else _out(run)


@router.get("/state")
async def state(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """{paused}: true while an admin (or the environment) has switched the analysis off, so the screen can say so before anyone presses a button."""
    return {"paused": await analysis_paused(db)}


@router.post("/run", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
async def run_again(
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> RunOut:
    """Runs the analysis now (for example after adding products one by one). It costs a little (the run's budget is shown)."""
    if not settings.onboarding_pipeline_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The analysis is switched off.")
    try:
        run = await create_run(db, current_user.organization_id, "manual", None, current_user.user_id)
    except RunRefused as refused:
        code = {"running": status.HTTP_409_CONFLICT, "client_limit": status.HTTP_429_TOO_MANY_REQUESTS}.get(refused.reason, status.HTTP_503_SERVICE_UNAVAILABLE)
        raise HTTPException(code, refused.message) from refused
    out = _out(run)
    await db.commit()
    from app.tasks.onboarding import run_onboarding_pipeline_task

    run_onboarding_pipeline_task.delay(str(current_user.organization_id), str(run.id))
    return out


@router.get("/insights")
async def insights(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    org = await db.get(Organization, current_user.organization_id)
    return {"generated_at": datetime.now(timezone.utc), "products": await build_insights(db, org)}
