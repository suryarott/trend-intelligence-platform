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
from app.models import RawSignal, Trend, TrendAlias

router = APIRouter(prefix="/trends", tags=["trends"])


class TrendResponse(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    trend_type: list[str] | None
    category: list[str] | None
    classification_confidence: float | None
    classification_needs_review: bool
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


class TrendDetailResponse(TrendResponse):
    signals: list[SignalResponse]
    aliases: list[str]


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
    return TrendDetailResponse(
        **TrendResponse.model_validate(trend).model_dump(),
        signals=[SignalResponse.model_validate(s) for s in signals],
        aliases=[a.alias_text for a in aliases],
    )
