"""Rank tracker (docs/KEYWORD_RANK_TRACKER_PROMPT.md, phase 1): where the client's Amazon listings rank under the phrases it tracks, the change
since about a week before, a top-10 / top-50 overview per product, each phrase's monthly searches and history. The maths and the rules on
which phrases are read are in app/rank_tracking.py. Everything here is the client's own data (RLS); the Amazon captures are read only for
the client's own phrases."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.config import settings
from app.db import get_db
from app.models import Product, TrackedKeyword
from app.rank_tracking import ProductRanks, RankPoint, clean_phrase, history, tracker

router = APIRouter(prefix="/rank-tracker", tags=["rank-tracker"])
REFRESH_DAYS = 6  # how often the collectors read a phrase (the ingestion engine's amazon_refresh_days), shown to the client


class TrackerOut(BaseModel):
    products: list[ProductRanks]
    available_phrases: list[str]  # the client's own phrases, read at no extra cost
    tracked: int  # phrases added by the client (the products' own phrases are not counted)
    cap: int
    refresh_days: int
    as_of: date | None  # the newest capture shown


class TrackIn(BaseModel):
    product_id: uuid.UUID
    phrase: str = Field(min_length=2, max_length=100)
    tag: str | None = Field(default=None, max_length=40)


class TrackedOut(BaseModel):
    id: str
    product_id: str
    phrase: str
    tag: str | None


@router.get("", response_model=TrackerOut)
async def get_tracker(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> TrackerOut:
    products, readable = await tracker(db)
    tracked = await db.scalar(select(func.count()).select_from(TrackedKeyword)) or 0
    days = [r.captured_on for p in products for r in p.phrases if r.captured_on]
    return TrackerOut(products=products, available_phrases=sorted(readable), tracked=tracked, cap=settings.tracked_keywords_per_org,
                      refresh_days=REFRESH_DAYS, as_of=max(days, default=None))


@router.get("/history", response_model=list[RankPoint])
async def get_history(
    product_id: uuid.UUID, phrase: str = Query(min_length=1, max_length=100),
    current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> list[RankPoint]:
    product = await db.get(Product, product_id)  # RLS: another client's product is simply not found
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    return await history(db, product, clean_phrase(phrase))


@router.post("/keywords", response_model=TrackedOut, status_code=201)
async def track(
    payload: TrackIn, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> TrackedOut:
    phrase = clean_phrase(payload.phrase)
    if len(phrase) < 2:
        raise HTTPException(status_code=422, detail="Enter a search phrase.")
    product = await db.get(Product, payload.product_id)
    if product is None:
        raise HTTPException(status_code=404, detail="Product not found")
    existing = await db.scalar(select(TrackedKeyword).where(TrackedKeyword.product_id == product.id, TrackedKeyword.phrase == phrase))
    if existing is None:
        if (await db.scalar(select(func.count()).select_from(TrackedKeyword)) or 0) >= settings.tracked_keywords_per_org:
            raise HTTPException(status_code=409, detail=f"You track {settings.tracked_keywords_per_org} phrases already: remove one to add another.")
        existing = TrackedKeyword(organization_id=current_user.organization_id, product_id=product.id, phrase=phrase,
                                  tag=(payload.tag or "").strip() or None)
        db.add(existing)
        await db.commit()
    return TrackedOut(id=str(existing.id), product_id=str(existing.product_id), phrase=existing.phrase, tag=existing.tag)


@router.delete("/keywords/{tracked_id}", status_code=204, response_class=Response)
async def untrack(
    tracked_id: uuid.UUID, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> Response:
    row = await db.get(TrackedKeyword, tracked_id)  # RLS: another client's row is not found
    if row is None:
        raise HTTPException(status_code=404, detail="Not tracked")
    await db.delete(row)
    await db.commit()
    return Response(status_code=204)
