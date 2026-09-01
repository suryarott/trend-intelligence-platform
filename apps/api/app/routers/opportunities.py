"""§20-22 Opportunities/Recommendations, plus §26/§27.7/§27.10-11's
act/dismiss actions. Tenant-scoped (RLS via the denormalized
organization_id on both tables — app/models.py's module docstring), so
every query here is implicitly narrowed to the caller's own org with no
explicit WHERE needed, same as products.py.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db, set_tenant
from app.models import Opportunity, Recommendation, Trend, TrendRelevanceScore

router = APIRouter(prefix="/opportunities", tags=["opportunities"])


class OpportunityResponse(BaseModel):
    id: uuid.UUID
    trend_id: uuid.UUID
    trend_name: str
    action: str
    status: str
    opportunity: float | None
    confidence: float | None
    lifecycle_stage: str | None
    created_at: str

    class Config:
        from_attributes = True


class OpportunityDetailResponse(OpportunityResponse):
    explanation: dict | None


def _to_response(opp: Opportunity, trend_name: str, opportunity_score, confidence_score, lifecycle_stage) -> OpportunityResponse:
    return OpportunityResponse(
        id=opp.id,
        trend_id=opp.trend_id,
        trend_name=trend_name,
        action=opp.action,
        status=opp.status,
        opportunity=opportunity_score,
        confidence=confidence_score,
        lifecycle_stage=lifecycle_stage,
        created_at=opp.created_at.isoformat(),
    )


@router.get("", response_model=list[OpportunityResponse])
async def list_opportunities(
    top: bool = Query(False, description="§27.7 Dashboard — sorted by Opportunity desc, IGNORE excluded"),
    limit: int = Query(10, ge=1, le=100),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[OpportunityResponse]:
    query = (
        select(
            Opportunity,
            Trend.name,
            TrendRelevanceScore.opportunity,
            TrendRelevanceScore.confidence,
            TrendRelevanceScore.lifecycle_stage,
        )
        .join(Trend, Trend.id == Opportunity.trend_id)
        .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
    )
    if top:
        query = query.where(Opportunity.action != "IGNORE", Opportunity.status == "active").order_by(
            TrendRelevanceScore.opportunity.desc()
        )
    else:
        query = query.order_by(Opportunity.created_at.desc())
    rows = (await db.execute(query.limit(limit))).all()
    return [_to_response(*row) for row in rows]


@router.get("/{opportunity_id}", response_model=OpportunityDetailResponse)
async def get_opportunity(
    opportunity_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OpportunityDetailResponse:
    row = (
        await db.execute(
            select(
                Opportunity,
                Trend.name,
                TrendRelevanceScore.opportunity,
                TrendRelevanceScore.confidence,
                TrendRelevanceScore.lifecycle_stage,
            )
            .join(Trend, Trend.id == Opportunity.trend_id)
            .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
            .where(Opportunity.id == opportunity_id)
        )
    ).first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found")
    opp, trend_name, opportunity_score, confidence_score, lifecycle_stage = row

    recommendation = await db.scalar(select(Recommendation).where(Recommendation.opportunity_id == opportunity_id))

    return OpportunityDetailResponse(
        **_to_response(opp, trend_name, opportunity_score, confidence_score, lifecycle_stage).model_dump(),
        explanation=recommendation.explanation_json if recommendation is not None else None,
    )


async def _get_own_opportunity(opportunity_id: uuid.UUID, db: AsyncSession) -> Opportunity:
    opp = await db.get(Opportunity, opportunity_id)
    if opp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found")
    return opp


@router.post("/{opportunity_id}/act", response_model=OpportunityResponse)
async def act_on_opportunity(
    opportunity_id: uuid.UUID,
    # §34: "Mark acting on / dismiss opportunity" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> OpportunityResponse:
    """§27.10/§27.11 "Mark as acted" / "Mark Acting On This"."""
    opp = await _get_own_opportunity(opportunity_id, db)
    opp.status = "acted"
    await db.commit()
    # set_tenant() is transaction-scoped (SET LOCAL — app/db.py) and the
    # commit above just closed that transaction; the follow-up query below
    # touches trend_relevance_scores, which IS RLS-protected (unlike
    # trends), so it would silently return nothing without this.
    await set_tenant(db, str(current_user.organization_id))
    row = (
        await db.execute(
            select(Trend.name, TrendRelevanceScore.opportunity, TrendRelevanceScore.confidence, TrendRelevanceScore.lifecycle_stage)
            .select_from(Opportunity)
            .join(Trend, Trend.id == Opportunity.trend_id)
            .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
            .where(Opportunity.id == opportunity_id)
        )
    ).first()
    return _to_response(opp, *row)


@router.post("/{opportunity_id}/dismiss", response_model=OpportunityResponse)
async def dismiss_opportunity(
    opportunity_id: uuid.UUID,
    # §34: "Mark acting on / dismiss opportunity" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> OpportunityResponse:
    """§27.10/§27.11 "Dismiss" / "Not Relevant" — BR-008: evaluate_alerts
    never fires for an opportunity once it's dismissed.
    """
    opp = await _get_own_opportunity(opportunity_id, db)
    opp.status = "dismissed"
    await db.commit()
    # set_tenant() is transaction-scoped (SET LOCAL — app/db.py) and the
    # commit above just closed that transaction; the follow-up query below
    # touches trend_relevance_scores, which IS RLS-protected (unlike
    # trends), so it would silently return nothing without this.
    await set_tenant(db, str(current_user.organization_id))
    row = (
        await db.execute(
            select(Trend.name, TrendRelevanceScore.opportunity, TrendRelevanceScore.confidence, TrendRelevanceScore.lifecycle_stage)
            .select_from(Opportunity)
            .join(Trend, Trend.id == Opportunity.trend_id)
            .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
            .where(Opportunity.id == opportunity_id)
        )
    ).first()
    return _to_response(opp, *row)
