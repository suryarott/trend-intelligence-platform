"""Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md §5) — extends Admin
Rules/Scoring Management to also manage `forecast_rules`, mirroring
apps/api/app/routers/admin_scoring_rules.py's list/create-draft/simulate/
publish/rollback shape exactly, ForecastRule in place of ScoringRule.

Sprint 14's own acceptance criterion, satisfied the identical structural
way admin_scoring_rules.py already satisfies scoring_rules' equivalent:
publish/rollback only ever flip which row has `active = true` — no
existing product_demand_signals.forecast_rules_version string is ever
touched, so "prior forecasts retain their original version reference"
holds by construction.

Simulate differs from admin_scoring_rules.py's version in one real way:
it needs no second (admin_db/BYPASSRLS) session and no re-derivation of
raw inputs at all. product_demand_signals already stores each of its four
weighted contributions (opportunity/search_volume/category/lifecycle) as
their own 0-100 columns (app/models.py's ProductDemandSignal) — recombining
them under a draft version's weights is pure arithmetic on already-
computed, already-cross-org-sampled evidence, not a re-run of
apps/forecasting-engine's own pipeline (which this service deliberately
never imports — no cross-service coupling, same principle as everywhere
else in this codebase). The one cross-tenant read this still needs (a
sample of recent signals spanning more than one org) goes through
get_admin_db(), same as admin_scoring_rules.py's simulate.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.db import get_admin_db, get_db
from app.models import ForecastRule, ProductDemandSignal

router = APIRouter(prefix="/admin/forecast-rules", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
_SIMULATE_SAMPLE_SIZE = 5


class ForecastRuleResponse(BaseModel):
    id: uuid.UUID
    version: str
    params_json: dict
    active: bool
    published_at: str | None
    created_at: str
    created_by: uuid.UUID | None


def _to_response(r: ForecastRule) -> ForecastRuleResponse:
    return ForecastRuleResponse(
        id=r.id,
        version=r.version,
        params_json=r.params_json,
        active=r.active,
        published_at=r.published_at.isoformat() if r.published_at else None,
        created_at=r.created_at.isoformat(),
        created_by=r.created_by,
    )


@router.get("", response_model=list[ForecastRuleResponse])
async def list_forecast_rules(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[ForecastRuleResponse]:
    rules = (await db.execute(select(ForecastRule).order_by(ForecastRule.created_at.desc()))).scalars().all()
    return [_to_response(r) for r in rules]


class ForecastRuleCreateRequest(BaseModel):
    version: str
    params_json: dict


@router.post("", response_model=ForecastRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_draft_version(
    payload: ForecastRuleCreateRequest,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ForecastRuleResponse:
    """Same BR-018 immutability discipline as admin_scoring_rules.py's
    identical endpoint: created inactive, never edited in place after —
    only ever replaced by a newer draft or activated as-is."""
    if "demand_signal" not in payload.params_json or "confidence_gate" not in payload.params_json:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="params_json must include 'demand_signal' weights and a top-level 'confidence_gate'",
        )
    existing = await db.scalar(select(ForecastRule).where(ForecastRule.version == payload.version))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Version {payload.version} already exists")

    rule = ForecastRule(
        version=payload.version,
        params_json=payload.params_json,
        active=False,
        created_by=current_user.user_id,
    )
    db.add(rule)
    await db.flush()  # assigns rule.id, needed for the audit row's entity_id below
    await write_audit_log(
        db, current_user.user_id, action="forecast_rules.create_draft", entity_type="forecast_rules", entity_id=rule.id,
        details={"version": rule.version},
    )
    await db.commit()
    return _to_response(rule)


class SimulateRow(BaseModel):
    product_id: uuid.UUID
    trend_id: uuid.UUID | None
    organization_id: uuid.UUID
    current_demand_signal: float
    simulated_demand_signal: float


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


def _recombine(signal: ProductDemandSignal, weights: dict) -> float | None:
    """The same final weighted-sum step
    apps/forecasting-engine/app/jobs/demand_signal.py::_demand_signal_formula
    performs, applied here to a row's already-stored contribution columns
    instead of freshly-derived inputs — see this module's own docstring
    for why re-deriving those inputs isn't needed (or wanted) here. None
    when a row is missing a contribution entirely (a category/
    neutral_prior fallback row, §2) — nothing meaningful to re-weight."""
    contributions = {
        "opportunity_weight": signal.opportunity_contribution,
        "search_volume_growth_weight": signal.search_volume_contribution,
        "category_popularity_weight": signal.category_contribution,
        "lifecycle_weight": signal.lifecycle_contribution,
    }
    if any(v is None for v in contributions.values()):
        return None
    return _clamp(sum(float(contributions[key]) * weights[key] for key in contributions))


@router.post("/{version}/simulate", response_model=list[SimulateRow])
async def simulate_version(
    version: str,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
    admin_db: AsyncSession = Depends(get_admin_db),
) -> list[SimulateRow]:
    draft = await db.scalar(select(ForecastRule).where(ForecastRule.version == version))
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")

    # Most-recently-computed product-level signals — real evidence,
    # spanning more than one org, same "sample trends" spirit as
    # admin_scoring_rules.py's simulate.
    sample_signals = (
        (
            await admin_db.execute(
                select(ProductDemandSignal)
                .where(ProductDemandSignal.signal_level == "product")
                .order_by(ProductDemandSignal.computed_at.desc())
                .limit(_SIMULATE_SAMPLE_SIZE)
            )
        )
        .scalars()
        .all()
    )

    rows = []
    for signal in sample_signals:
        simulated = _recombine(signal, draft.params_json["demand_signal"])
        if simulated is None:
            continue
        rows.append(
            SimulateRow(
                product_id=signal.product_id,
                trend_id=signal.trend_id,
                organization_id=signal.organization_id,
                current_demand_signal=float(signal.demand_signal),
                simulated_demand_signal=simulated,
            )
        )
    return rows


@router.post("/{version}/publish", response_model=ForecastRuleResponse)
async def publish_version(
    version: str,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ForecastRuleResponse:
    target = await db.scalar(select(ForecastRule).where(ForecastRule.version == version))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")
    if target.active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already active")

    now = datetime.now(timezone.utc)
    await db.execute(ForecastRule.__table__.update().where(ForecastRule.active.is_(True)).values(active=False))
    target.active = True
    target.published_at = target.published_at or now
    if target.created_by is None:
        target.created_by = current_user.user_id
    await write_audit_log(
        db, current_user.user_id, action="forecast_rules.publish", entity_type="forecast_rules", entity_id=target.id,
        details={"version": target.version},
    )
    await db.commit()
    return _to_response(target)


class RollbackRequest(BaseModel):
    version: str


@router.post("/rollback", response_model=ForecastRuleResponse)
async def rollback_version(
    payload: RollbackRequest,
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ForecastRuleResponse:
    target = await db.scalar(select(ForecastRule).where(ForecastRule.version == payload.version))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version not found")
    if target.published_at is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This version was never published — nothing to roll back to")
    if target.active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Already active")

    await db.execute(ForecastRule.__table__.update().where(ForecastRule.active.is_(True)).values(active=False))
    target.active = True
    await write_audit_log(
        db, current_user.user_id, action="forecast_rules.rollback", entity_type="forecast_rules", entity_id=target.id,
        details={"version": target.version},
    )
    await db.commit()
    return _to_response(target)
