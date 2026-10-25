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

Both targets need opportunities, and on 2026-10-09 production held 3 validated trends and no opportunity above IGNORE, so neither can be
measured yet. `/admin/pilot-metrics/activity` counts what a client does instead, from tables that already record it (no click tracking).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db
from app.outcome_ledger import scored_rows
from app.outcomes import accuracy_record
from app.models import (
    DemandEvent, OnboardingRun, Opportunity, OpportunityFeedback, Organization, PriceEvent, Product, ProductPriceTracking,
    PurchaseOverride, ResearchReport, TrendRelevanceScore,
)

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


# --- what each client does: counted from the records their actions leave ---------------------------------------------------------------


class PilotActivityRow(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    joined_at: datetime
    products: int
    first_value_minutes: float | None  # from the client existing to their first finished analysis; None until one has finished
    analysis_runs: int  # in the window
    followed_prices: int  # products whose prices they follow now
    price_changes: int  # market changes found for them in the window ...
    demand_signals: int  # ... and demand signals
    actions: int  # deliberate things in the window: a product followed, a change or signal acknowledged, a buy-list line overridden, a research report, an opportunity rated
    last_activity_at: datetime | None  # the latest of those, or of an analysis run


class PilotActivityResponse(BaseModel):
    window_days: int
    organizations: list[PilotActivityRow]


async def _counts(admin_db: AsyncSession, column, *where) -> dict[uuid.UUID, int]:
    rows = await admin_db.execute(select(column, func.count()).where(*where).group_by(column))
    return {org: n for org, n in rows.all()}


async def _latest(admin_db: AsyncSession, org_column, stamp, *where) -> dict[uuid.UUID, datetime]:
    rows = await admin_db.execute(select(org_column, func.max(stamp)).where(*where, stamp.is_not(None)).group_by(org_column))
    return {org: at for org, at in rows.all()}


async def compute_pilot_activity(admin_db: AsyncSession, window_days: int) -> PilotActivityResponse:
    since = datetime.now(timezone.utc) - timedelta(days=window_days)
    orgs = (await admin_db.execute(select(Organization).where(Organization.status != "platform").order_by(Organization.created_at))).scalars().all()
    products = await _counts(admin_db, Product.organization_id, Product.status != "watchlist")
    runs = await _counts(admin_db, OnboardingRun.organization_id, OnboardingRun.created_at >= since)
    followed = await _counts(admin_db, ProductPriceTracking.organization_id, ProductPriceTracking.status == "active")
    price_found = await _counts(admin_db, PriceEvent.organization_id, PriceEvent.created_at >= since)
    demand_found = await _counts(admin_db, DemandEvent.organization_id, DemandEvent.created_at >= since)
    first_done = dict((await admin_db.execute(
        select(OnboardingRun.organization_id, func.min(OnboardingRun.finished_at)).where(OnboardingRun.status == "completed").group_by(OnboardingRun.organization_id)
    )).all())

    # Each source of "the client did something": (how many in the window, when the latest was).
    sources = [
        (await _counts(admin_db, ProductPriceTracking.organization_id, ProductPriceTracking.created_at >= since),
         await _latest(admin_db, ProductPriceTracking.organization_id, ProductPriceTracking.created_at)),
        (await _counts(admin_db, PriceEvent.organization_id, PriceEvent.acknowledged_at >= since),
         await _latest(admin_db, PriceEvent.organization_id, PriceEvent.acknowledged_at)),
        (await _counts(admin_db, DemandEvent.organization_id, DemandEvent.acknowledged_at >= since),
         await _latest(admin_db, DemandEvent.organization_id, DemandEvent.acknowledged_at)),
        (await _counts(admin_db, PurchaseOverride.organization_id, PurchaseOverride.created_at >= since),
         await _latest(admin_db, PurchaseOverride.organization_id, PurchaseOverride.created_at)),
        (await _counts(admin_db, ResearchReport.organization_id, ResearchReport.created_at >= since),
         await _latest(admin_db, ResearchReport.organization_id, ResearchReport.created_at)),
        (await _counts(admin_db, OpportunityFeedback.organization_id, OpportunityFeedback.created_at >= since),
         await _latest(admin_db, OpportunityFeedback.organization_id, OpportunityFeedback.created_at)),
    ]
    last_run = await _latest(admin_db, OnboardingRun.organization_id, OnboardingRun.created_at)

    rows = []
    for org in orgs:
        stamps = [latest[org.id] for _, latest in sources if org.id in latest] + ([last_run[org.id]] if org.id in last_run else [])
        done = first_done.get(org.id)
        rows.append(PilotActivityRow(
            organization_id=org.id, organization_name=org.name, joined_at=org.created_at, products=products.get(org.id, 0),
            first_value_minutes=round((done - org.created_at).total_seconds() / 60, 1) if done else None,
            analysis_runs=runs.get(org.id, 0), followed_prices=followed.get(org.id, 0),
            price_changes=price_found.get(org.id, 0), demand_signals=demand_found.get(org.id, 0),
            actions=sum(counts.get(org.id, 0) for counts, _ in sources), last_activity_at=max(stamps) if stamps else None,
        ))
    return PilotActivityResponse(window_days=window_days, organizations=rows)


class AccuracyRecordResponse(BaseModel):
    """The pooled, anonymous accuracy record across every client (app/outcomes.py accuracy_record): counts always, shares only
    once `ready`. No client or product names."""
    ready: bool
    weeks: int
    clients: int
    judged: int
    right_sized: int
    too_little: int
    too_much: int
    unclear: int
    repeats: int = 0  # the same product's advice again while an earlier one's days were not over: not a separate decision
    stale_stock: int = 0  # made on a stock count over a week old: no verdict
    min_weeks: int
    min_judged: int
    tolerance_pct: int
    pct_right: float | None
    forecast_wmape: float | None
    naive_wmape: float | None
    improvement_pct: int | None


@router.get("/accuracy", response_model=AccuracyRecordResponse)
async def get_accuracy_record(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> AccuracyRecordResponse:
    """How often the restock quantities were about right, pooled over every client's scored orders in the last year (forecasts:
    the last 26 weeks, the client scorecard's window)."""
    today = datetime.now(timezone.utc).date()
    forecast_rows, rec_rows = await scored_rows(admin_db, today - timedelta(weeks=26), today - timedelta(weeks=52))
    return AccuracyRecordResponse(**accuracy_record(forecast_rows, rec_rows))


@router.get("/activity", response_model=PilotActivityResponse)
async def get_pilot_activity(
    days: int = Query(14, ge=1, le=365, description="Window: what each client did in the last N days (pilot = 14)"),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> PilotActivityResponse:
    return await compute_pilot_activity(admin_db, days)
