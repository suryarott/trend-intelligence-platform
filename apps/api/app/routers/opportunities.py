"""§20-22 Opportunities/Recommendations, plus §26/§27.7/§27.10-11's
act/dismiss actions. Tenant-scoped (RLS via the denormalized
organization_id on both tables — app/models.py's module docstring), so
every query here is implicitly narrowed to the caller's own org with no
explicit WHERE needed, same as products.py.
"""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db, set_tenant
from app.models import (
    Opportunity,
    OpportunityFeedback,
    Product,
    PurchaseRecommendation,
    RawSignal,
    Recommendation,
    Trend,
    TrendAlias,
    TrendProductMapping,
    TrendRelevanceScore,
)

FEEDBACK_RATINGS = ("accurate", "inaccurate")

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
    response: Response,
    top: bool = Query(False, description="§27.7 Dashboard — sorted by Opportunity desc, IGNORE excluded"),
    limit: int = Query(10, ge=1, le=100),
    offset: int = Query(0, ge=0, description="Pagination offset"),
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
        .where(Opportunity.status != "expired")
    )
    if top:
        query = query.where(Opportunity.action != "IGNORE", Opportunity.status == "active").order_by(
            TrendRelevanceScore.opportunity.desc()
        )
    else:
        query = query.order_by(Opportunity.created_at.desc())

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    response.headers["X-Total-Count"] = str(total)

    rows = (await db.execute(query.offset(offset).limit(limit))).all()
    return [_to_response(*row) for row in rows]


# --- manual exploration ------------------------------------------------------


class ExploreProduct(BaseModel):
    product_id: uuid.UUID
    name: str
    sku: str | None
    similarity: float  # 0-1, trend vs product description embeddings
    mapped: bool  # True = already matched by the pipeline (BR-005 threshold)


class ExploreResult(BaseModel):
    trend_id: uuid.UUID
    name: str
    lifecycle_stage: str | None
    category: list[str] | None
    signal_count: int
    source_count: int
    total_engagement: int
    # This org's opportunity for the trend, when the pipeline created one.
    opportunity_id: uuid.UUID | None = None
    action: str | None = None
    opportunity: float | None = None
    opportunity_status: str | None = None
    closest_products: list[ExploreProduct]


# Registered before /{opportunity_id} so "explore" isn't parsed as an id.
@router.get("/explore", response_model=list[ExploreResult])
async def explore(
    q: str = Query(..., min_length=2, max_length=100, description="Any product idea or trend, e.g. 'matcha'"),
    limit: int = Query(12, ge=1, le=50),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ExploreResult]:
    """Manual opportunity search: find detected trends matching a phrase —
    in the trend name, any alias, or the text of its signals — whether or
    not they matched this client's catalog, then show how each relates to
    the client: their opportunity if one exists, and their closest
    products by meaning (trend centroid vs product description embedding,
    both already computed), so an unmatched trend still shows what it
    would apply to."""
    pattern = f"%{q.strip().replace('%', '').replace('_', ' ')}%"
    trends = (
        (
            await db.execute(
                select(Trend)
                .where(
                    Trend.status != "merged",
                    or_(
                        Trend.name.ilike(pattern),
                        exists().where(TrendAlias.trend_id == Trend.id, TrendAlias.alias_text.ilike(pattern)),
                        exists().where(RawSignal.trend_id == Trend.id, RawSignal.raw_text.ilike(pattern)),
                    ),
                )
                .order_by(Trend.signal_count.desc(), Trend.total_engagement.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if not trends:
        return []
    trend_ids = [t.id for t in trends]

    # Latest opportunity per trend for this org (RLS scopes to the caller's org).
    opps: dict = {}
    for opp, score in (
        await db.execute(
            select(Opportunity, TrendRelevanceScore.opportunity)
            .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
            .where(Opportunity.trend_id.in_(trend_ids), Opportunity.status != "expired")
            .order_by(Opportunity.created_at.desc())
        )
    ).all():
        opps.setdefault(opp.trend_id, (opp, score))
    mapped = {
        (t, p)
        for t, p in (
            await db.execute(
                select(TrendProductMapping.trend_id, TrendProductMapping.product_id).where(
                    TrendProductMapping.trend_id.in_(trend_ids)
                )
            )
        ).all()
    }

    results = []
    for trend in trends:
        closest: list[ExploreProduct] = []
        if trend.centroid_embedding is not None:
            distance = Product.description_embedding.cosine_distance(trend.centroid_embedding)
            for product, dist in (
                await db.execute(
                    select(Product, distance)
                    .where(Product.description_embedding.is_not(None), Product.status == "active")
                    .order_by(distance)
                    .limit(3)
                )
            ).all():
                closest.append(
                    ExploreProduct(
                        product_id=product.id,
                        name=product.name,
                        sku=product.sku,
                        similarity=round(max(0.0, 1 - float(dist)), 3),
                        mapped=(trend.id, product.id) in mapped,
                    )
                )
        opp, score = opps.get(trend.id, (None, None))
        results.append(
            ExploreResult(
                trend_id=trend.id,
                name=trend.name,
                lifecycle_stage=trend.lifecycle_stage,
                category=trend.category,
                signal_count=trend.signal_count,
                source_count=trend.source_count,
                total_engagement=trend.total_engagement,
                opportunity_id=opp.id if opp else None,
                action=opp.action if opp else None,
                opportunity=score,
                opportunity_status=opp.status if opp else None,
                closest_products=closest,
            )
        )
    return results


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


class PurchaseRecommendationResponse(BaseModel):
    """Addendum §42.5's Opportunity Detail delta — the recommendation for
    this opportunity's PRIMARY mapped product, read from the same frozen
    Recommendation.explanation_json.affected_products[0] the page's own
    title is built from (app/tasks/opportunity.py's _write_recommendation),
    not re-derived from live TrendProductMapping.match_score ordering —
    match scores are recomputed on their own cycle (app/tasks/mapping.py),
    so a live re-derivation could pick a different "primary" product than
    the one the title/explanation already committed to for this opportunity.
    """

    product_id: uuid.UUID
    trend_id: uuid.UUID | None
    demand_uplift_multiplier: float
    projected_demand_units: int
    safety_stock_units: int
    recommended_qty: int
    risk_level: str
    trend_driven: bool
    computed_at: str


def _to_purchase_recommendation_response(rec: PurchaseRecommendation) -> PurchaseRecommendationResponse:
    return PurchaseRecommendationResponse(
        product_id=rec.product_id,
        trend_id=rec.trend_id,
        demand_uplift_multiplier=float(rec.demand_uplift_multiplier),
        projected_demand_units=rec.projected_demand_units,
        safety_stock_units=rec.safety_stock_units,
        recommended_qty=rec.recommended_qty,
        risk_level=rec.risk_level,
        trend_driven=rec.trend_driven,
        computed_at=rec.computed_at.isoformat(),
    )


@router.get("/{opportunity_id}/purchase-recommendation", response_model=PurchaseRecommendationResponse | None)
async def get_opportunity_purchase_recommendation(
    opportunity_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PurchaseRecommendationResponse | None:
    """Null body (not 404) when there's simply nothing to show yet — no
    mapped product has inventory data, or compute_purchase_recommendations
    hasn't run since the mapping was created (§42.6). 404 stays reserved
    for "this opportunity doesn't exist / isn't yours."
    """
    opp = await db.get(Opportunity, opportunity_id)
    if opp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found")

    recommendation = await db.scalar(select(Recommendation).where(Recommendation.opportunity_id == opportunity_id))
    affected_products = (recommendation.explanation_json or {}).get("affected_products") if recommendation else None
    if not affected_products:
        return None
    primary_product_id = affected_products[0]["product_id"]

    rec = await db.scalar(
        select(PurchaseRecommendation).where(
            PurchaseRecommendation.product_id == primary_product_id,
            PurchaseRecommendation.trend_id == opp.trend_id,
        )
    )
    if rec is None:
        return None
    return _to_purchase_recommendation_response(rec)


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


class FeedbackRequest(BaseModel):
    rating: str = Field(..., description="'accurate' or 'inaccurate'")
    note: str | None = None


class FeedbackResponse(BaseModel):
    opportunity_id: uuid.UUID
    rating: str
    note: str | None
    submitted_at: str

    class Config:
        from_attributes = True


@router.get("/{opportunity_id}/feedback", response_model=FeedbackResponse | None)
async def get_opportunity_feedback(
    opportunity_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> FeedbackResponse | None:
    """Null (not 404) when nobody at this org has submitted feedback on
    this opportunity yet — same "no data yet is a normal state"
    convention as get_product_demand_signal etc."""
    await _get_own_opportunity(opportunity_id, db)
    feedback = await db.scalar(
        select(OpportunityFeedback).where(OpportunityFeedback.opportunity_id == opportunity_id)
    )
    if feedback is None:
        return None
    return FeedbackResponse(
        opportunity_id=feedback.opportunity_id,
        rating=feedback.rating,
        note=feedback.note,
        submitted_at=(feedback.updated_at or feedback.created_at).isoformat(),
    )


@router.post("/{opportunity_id}/feedback", response_model=FeedbackResponse)
async def submit_opportunity_feedback(
    opportunity_id: uuid.UUID,
    payload: FeedbackRequest,
    # §34's own named "Submit feedback/outcomes" row — same client_admin +
    # client_manager gating as act/dismiss, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> FeedbackResponse:
    """Was this recommendation actually right, in hindsight? — distinct
    from act_on_opportunity/dismiss_opportunity above, which record
    whether the client chose to ACT on it, not whether it turned out to
    be correct (see OpportunityFeedback's own model docstring for why
    these two are kept separate rather than reusing Opportunity.status).

    Upserts on resubmission (one row per opportunity, org-wide judgment —
    a client revising their own prior call overwrites it, rather than
    accumulating a growing log of the same opportunity's feedback), same
    "get-or-create" pattern as update_product_inventory.
    """
    if payload.rating not in FEEDBACK_RATINGS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"rating must be one of {FEEDBACK_RATINGS}",
        )
    await _get_own_opportunity(opportunity_id, db)

    feedback = await db.scalar(
        select(OpportunityFeedback).where(OpportunityFeedback.opportunity_id == opportunity_id)
    )
    if feedback is None:
        feedback = OpportunityFeedback(
            opportunity_id=opportunity_id,
            organization_id=current_user.organization_id,
            rating=payload.rating,
            note=payload.note,
            submitted_by=current_user.user_id,
        )
        db.add(feedback)
    else:
        feedback.rating = payload.rating
        feedback.note = payload.note
        feedback.submitted_by = current_user.user_id
        feedback.updated_at = datetime.now(timezone.utc)
    await db.commit()

    return FeedbackResponse(
        opportunity_id=opportunity_id,
        rating=feedback.rating,
        note=feedback.note,
        submitted_at=(feedback.updated_at or feedback.created_at).isoformat(),
    )
