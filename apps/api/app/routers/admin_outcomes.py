"""How the forecasts and restock recommendations have done across all clients: the platform's own report card, from the
outcome ledger (app/outcome_ledger.py). Per client, pooled over everyone, and split by the version of the forecast code
and of the scoring rules, so a change (for example publishing scoring rules v3.1) can be judged on real outcomes.

Cross-tenant, so it reads through get_admin_db() (app_admin, BYPASSRLS, SELECT-only; migration 0057 grants the ledger tables).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db
from app.models import (
    ForecastWeekOutcome,
    Organization,
    PurchaseRecommendationOutcome,
    PurchaseRecommendationSnapshot,
)
from app.outcomes import forecast_scorecard, recommendation_scorecard
from app.product_forecasts import today_utc

router = APIRouter(prefix="/admin/outcomes", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")


class OrgOutcomes(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    forecast_weeks_scored: int
    wmape: float | None
    naive_wmape: float | None
    improvement_pct: int
    range_coverage: float | None
    recommendations_scored: int
    pct_right: float | None


class OutcomesResponse(BaseModel):
    window_weeks: int
    forecasts: dict
    recommendations: dict
    by_engine_version: list[dict]
    by_rules_version: list[dict]
    organizations: list[OrgOutcomes]


async def compute_outcomes(admin_db: AsyncSession, weeks: int) -> OutcomesResponse:
    today = today_utc()
    since = today - timedelta(weeks=weeks)
    orgs = (await admin_db.execute(select(Organization).where(Organization.status != "platform"))).scalars().all()
    o = ForecastWeekOutcome
    forecast_rows = [
        {"org": r[0], "product_id": r[1], "week_start": r[2], "weeks_ahead": r[3], "method": r[4], "engine_version": r[5] or "unknown",
         "forecast": float(r[6]), "actual": float(r[7]), "abs_error": float(r[8]), "naive_abs_error": None if r[9] is None else float(r[9]), "in_range": r[10]}
        for r in (await admin_db.execute(
            select(o.organization_id, o.product_id, o.week_start, o.weeks_ahead, o.method, o.engine_version, o.forecast, o.actual, o.abs_error, o.naive_abs_error, o.in_range)
            .where(o.week_start >= since)
        )).all()
    ]
    ro, rs = PurchaseRecommendationOutcome, PurchaseRecommendationSnapshot
    rec_rows = [
        {"org": r[0], "verdict": r[1], "recommended_qty": r[2], "needed_units": r[3], "rate_source": r[4], "trend_driven": r[5], "rules_version": r[6]}
        for r in (await admin_db.execute(
            select(ro.organization_id, ro.verdict, ro.recommended_qty, ro.needed_units, rs.rate_source, rs.trend_driven, rs.scoring_rules_version)
            .join(rs, rs.id == ro.snapshot_id).where(ro.window_start >= today - timedelta(weeks=52))
        )).all()
    ]

    def split(rows, key):
        buckets = defaultdict(list)
        for r in rows:
            buckets[r[key]].append(r)
        return buckets

    fc_by_org, rec_by_org = split(forecast_rows, "org"), split(rec_rows, "org")
    per_org = []
    for org in orgs:
        f, r = forecast_scorecard(fc_by_org.get(org.id, [])), recommendation_scorecard(rec_by_org.get(org.id, []))
        per_org.append(OrgOutcomes(
            organization_id=org.id, organization_name=org.name, forecast_weeks_scored=f["scored_weeks"], wmape=f["wmape"], naive_wmape=f["naive_wmape"],
            improvement_pct=f["improvement_pct"], range_coverage=f["range_coverage"], recommendations_scored=r["scored"], pct_right=r["pct_right"],
        ))
    by_engine = []
    for version, part in sorted(split(forecast_rows, "engine_version").items()):
        card = forecast_scorecard(part)
        by_engine.append({"engine_version": version, "scored": card["scored_weeks"], "wmape": card["wmape"], "naive_wmape": card["naive_wmape"], "range_coverage": card["range_coverage"]})
    by_rules = []
    for version, part in sorted(split(rec_rows, "rules_version").items()):
        card = recommendation_scorecard(part)
        by_rules.append({"rules_version": version, "scored": card["scored"], "pct_right": card["pct_right"], "units_over": card["units_over"], "units_short": card["units_short"]})
    return OutcomesResponse(
        window_weeks=weeks, forecasts=forecast_scorecard(forecast_rows), recommendations=recommendation_scorecard(rec_rows),
        by_engine_version=by_engine, by_rules_version=by_rules, organizations=per_org,
    )


@router.get("", response_model=OutcomesResponse)
async def get_outcomes(
    weeks: int = Query(26, ge=1, le=104, description="Forecast weeks to look back over"),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> OutcomesResponse:
    return await compute_outcomes(admin_db, weeks)
