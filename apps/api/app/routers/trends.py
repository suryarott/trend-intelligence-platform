"""§12-14 Trends — read-only for now. No Screens bullet in Sprint 3-4's
plan (the Trend Explorer/Detail UI is Sprint 8); these two endpoints exist
so the detection pipeline can be verified over HTTP and so Sprint 8 has
something to build against later.

Trends are platform-wide, not tenant data (app/models.py's module
docstring) — any authenticated user from any org can read any trend.
get_current_user() is still required (no anonymous access), even though
its set_tenant() call is a no-op for tables with no RLS policy.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.models import Product, RawSignal, Trend, TrendAlias, TrendProductMapping

router = APIRouter(prefix="/trends", tags=["trends"])


class TrendResponse(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    trend_type: list[str] | None
    category: list[str] | None
    classification_confidence: float | None
    classification_needs_review: bool
    lifecycle_stage: str | None
    source_count: int
    signal_count: int
    total_engagement: int
    merged_into_id: uuid.UUID | None

    class Config:
        from_attributes = True


class SignalResponse(BaseModel):
    id: uuid.UUID
    source: str
    raw_text: str
    language: str | None
    engagement: int | None

    class Config:
        from_attributes = True


class MappedProductResponse(BaseModel):
    product_id: uuid.UUID
    product_name: str
    match_score: float


class TrendDetailResponse(TrendResponse):
    signals: list[SignalResponse]
    aliases: list[str]
    # §17 exit criteria: a mapped product/trend pair appears on Trend
    # Detail too, not just Product Detail. RLS on trend_product_mapping
    # means this naturally scopes to the caller's own org's products —
    # never another org's, even though the trend itself is platform-wide.
    mapped_products: list[MappedProductResponse]


@router.get("", response_model=list[TrendResponse])
async def list_trends(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[TrendResponse]:
    result = await db.execute(select(Trend).order_by(Trend.signal_count.desc()))
    return [TrendResponse.model_validate(t) for t in result.scalars().all()]


@router.get("/{trend_id}", response_model=TrendDetailResponse)
async def get_trend(
    trend_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TrendDetailResponse:
    trend = await db.get(Trend, trend_id)
    if trend is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trend not found")
    signals = (await db.execute(select(RawSignal).where(RawSignal.trend_id == trend_id))).scalars().all()
    aliases = (await db.execute(select(TrendAlias).where(TrendAlias.trend_id == trend_id))).scalars().all()
    mappings = (
        (
            await db.execute(
                select(TrendProductMapping, Product.name)
                .join(Product, Product.id == TrendProductMapping.product_id)
                .where(TrendProductMapping.trend_id == trend_id)
            )
        )
        .all()
    )
    return TrendDetailResponse(
        **TrendResponse.model_validate(trend).model_dump(),
        signals=[SignalResponse.model_validate(s) for s in signals],
        aliases=[a.alias_text for a in aliases],
        mapped_products=[
            MappedProductResponse(product_id=m.product_id, product_name=name, match_score=m.match_score)
            for m, name in mappings
        ],
    )
