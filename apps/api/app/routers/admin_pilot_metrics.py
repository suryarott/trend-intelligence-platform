"""Pilot success metrics, per client org — the two targets the pilot is
judged on (docs/PILOT_RUNBOOK.md, project review Phase 4):

- **Precision@10 >= 70%.** Of the org's top-10 opportunities surfaced in
  the window, ranked by Opportunity score the way the dashboard ranks them
  (IGNORE excluded), the share the client rated 'accurate' — out of those
  they rated at all. `top10_rated` is returned alongside, because 2 of 2
  rated accurate is not the same evidence as 7 of 10.
- **Adoption >= 25%.** Of all non-IGNORE opportunities surfaced to the org
  in the window, the share the client acted on (status 'acted').

The top-10 set includes opportunities the client has since acted on or
dismissed. Status changes after something is surfaced, and dropping
dismissed items would hide exactly the misses precision should count.

Cross-tenant, so it reads through get_admin_db() (app_admin, BYPASSRLS,
SELECT-only; migration 0038 grants the two tables it needs).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db
from app.models import Opportunity, OpportunityFeedback, Organization, TrendRelevanceScore

router = APIRouter(prefix="/admin/pilot-metrics", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")

PRECISION_TARGET = 0.70
ADOPTION_TARGET = 0.25
TOP_N = 10


class PilotMetricsRow(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    surfaced: int  # non-IGNORE opportunities created in the window
    acted: int
    adoption_rate: float | None  # acted / surfaced; None when nothing surfaced
    top10_rated: int  # how many of the top 10 the client has rated
    top10_accurate: int
    precision_at_10: float | None  # accurate / rated within the top 10; None when none rated
    meets_precision_target: bool | None
    meets_adoption_target: bool | None


class PilotMetricsResponse(BaseModel):
    window_days: int
    precision_target: float
    adoption_target: float
    organizations: list[PilotMetricsRow]


async def compute_pilot_metrics(admin_db: AsyncSession, window_days: int) -> PilotMetricsResponse:
    since = datetime.now(timezone.utc) - timedelta(days=window_days)
    orgs = (await admin_db.execute(select(Organization).where(Organization.status != "platform"))).scalars().all()

    rows = (
        await admin_db.execute(
            select(
                Opportunity.organization_id,
                Opportunity.status,
                TrendRelevanceScore.opportunity,
                OpportunityFeedback.rating,
            )
            .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
            .outerjoin(OpportunityFeedback, OpportunityFeedback.opportunity_id == Opportunity.id)
            .where(
                Opportunity.organization_id.in_([o.id for o in orgs]),
                Opportunity.action != "IGNORE",
                Opportunity.status != "expired",  # retired by the system, not ignored by the client
                Opportunity.created_at >= since,
            )
        )
    ).all()
    by_org: dict[uuid.UUID, list] = {}
    for org_id, status, score, rating in rows:
        by_org.setdefault(org_id, []).append((status, score, rating))

    result = []
    for org in orgs:
        items = by_org.get(org.id, [])
        surfaced = len(items)
        acted = sum(1 for status, _, _ in items if status == "acted")
        # Same ordering as GET /opportunities?top=true; unscored last.
        top = sorted(items, key=lambda i: (i[1] is None, -(i[1] or 0)))[:TOP_N]
        rated = [rating for _, _, rating in top if rating is not None]
        accurate = sum(1 for rating in rated if rating == "accurate")
        adoption = acted / surfaced if surfaced else None
        precision = accurate / len(rated) if rated else None
        result.append(
            PilotMetricsRow(
                organization_id=org.id,
                organization_name=org.name,
                surfaced=surfaced,
                acted=acted,
                adoption_rate=adoption,
                top10_rated=len(rated),
                top10_accurate=accurate,
                precision_at_10=precision,
                meets_precision_target=None if precision is None else precision >= PRECISION_TARGET,
                meets_adoption_target=None if adoption is None else adoption >= ADOPTION_TARGET,
            )
        )
    return PilotMetricsResponse(
        window_days=window_days,
        precision_target=PRECISION_TARGET,
        adoption_target=ADOPTION_TARGET,
        organizations=result,
    )


@router.get("", response_model=PilotMetricsResponse)
async def get_pilot_metrics(
    days: int = Query(14, ge=1, le=365, description="Window: opportunities surfaced in the last N days (pilot = 14)"),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> PilotMetricsResponse:
    return await compute_pilot_metrics(admin_db, days)
