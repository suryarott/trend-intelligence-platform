"""§20-22 Opportunities/Recommendations — read-only for now, same
reasoning as app/routers/trends.py: no Screens bullet until Sprint 8's
Opportunity Detail / dashboard, these endpoints exist so the scoring +
recommendation pipeline can be verified over HTTP.

Unlike trends.py, these ARE tenant-scoped (RLS via the denormalized
organization_id on both tables — app/models.py's module docstring), so
every query here is implicitly narrowed to the caller's own org with no
explicit WHERE needed, same as products.py.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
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


@router.get("", response_model=list[OpportunityResponse])
async def list_opportunities(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[OpportunityResponse]:
    rows = (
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
            .order_by(Opportunity.created_at.desc())
        )
    ).all()
    return [
        OpportunityResponse(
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
        for opp, trend_name, opportunity_score, confidence_score, lifecycle_stage in rows
    ]


@router.get("/{opportunity_id}", response_model=OpportunityDetailResponse)
async def get_opportunity(
    opportunity_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OpportunityDetailResponse:
    row = (
        await db.execute(
            select(Opportunity, Trend.name, TrendRelevanceScore.opportunity, TrendRelevanceScore.confidence, TrendRelevanceScore.lifecycle_stage)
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
        id=opp.id,
        trend_id=opp.trend_id,
        trend_name=trend_name,
        action=opp.action,
        status=opp.status,
        opportunity=opportunity_score,
        confidence=confidence_score,
        lifecycle_stage=lifecycle_stage,
        created_at=opp.created_at.isoformat(),
        explanation=recommendation.explanation_json if recommendation is not None else None,
    )
