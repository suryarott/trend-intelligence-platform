"""Market discovery: the product categories a client chooses to explore (app/market_discovery.py). List, add and remove; the products
found for them show in the upside list (GET /upside), the same as industry ideas. Also trending by category (app/category_charts.py): the
Amazon departments with chart readings in this market, and one department's climbers, their velocity and its New Releases; and one
department's best-selling lists on every marketplace with the market analysis (app/category_market.py)."""

import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.category_charts import CategoryTrending, ChartCategory, category_trending, chart_categories, valid_path
from app.category_market import CategoryMarket, category_market
from app.config import settings
from app.db import get_db
from app.market_discovery import MAX_CATEGORIES, CategoryError, CategoryLimit, DuplicateCategory, add_category, list_categories, remove_category
from app.market_trend import search_keyword
from app.meta_ads import MetaAds, meta_ads

router = APIRouter(prefix="/market-discovery", tags=["market-discovery"])
META_ADS_DAYS = 14  # a Meta ads search older than this is not shown: each phrase is searched about weekly


class CategoryIn(BaseModel):
    phrase: str


class CategoryOut(BaseModel):
    id: str
    phrase: str
    first_searched_on: date | None  # the first day its Amazon search was read; None = waiting for the next collector run
    meta_ads: MetaAds | None = None  # brands running Meta ads for it now (app/meta_ads.py); None = not searched yet


class CategoriesOut(BaseModel):
    categories: list[CategoryOut]
    limit: int


@router.get("/categories", response_model=CategoriesOut)
async def categories(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> CategoriesOut:
    rows = [(p, search_keyword(p) or p.name, day) for p, day in await list_categories(db)]
    since = datetime.now(timezone.utc).date() - timedelta(days=META_ADS_DAYS)
    ads = await meta_ads(db, {phrase for _, phrase, _ in rows}, settings.market, since)
    return CategoriesOut(categories=[CategoryOut(id=str(p.id), phrase=phrase, first_searched_on=day, meta_ads=ads.get(phrase)) for p, phrase, day in rows],
                         limit=MAX_CATEGORIES)


@router.post("/categories", response_model=CategoryOut, status_code=201)
async def add(
    payload: CategoryIn, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> CategoryOut:
    try:
        product = await add_category(db, current_user.organization_id, payload.phrase)
    except DuplicateCategory as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CategoryLimit as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CategoryError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await db.commit()
    return CategoryOut(id=str(product.id), phrase=product.name, first_searched_on=None)


@router.delete("/categories/{category_id}", status_code=204, response_class=Response)
async def remove(
    category_id: uuid.UUID, current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)), db: AsyncSession = Depends(get_db),
) -> Response:
    if not await remove_category(db, current_user.organization_id, category_id):
        raise HTTPException(status_code=404, detail="Not one of your categories")
    await db.commit()
    return Response(status_code=204)


@router.get("/charts", response_model=list[ChartCategory])
async def charts(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> list[ChartCategory]:
    return await chart_categories(db)


@router.get("/charts/trending", response_model=CategoryTrending)
async def trending(
    category: str = Query(..., max_length=60), current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> CategoryTrending:
    if not valid_path(category):
        raise HTTPException(status_code=422, detail="Not a chart category")
    result = await category_trending(db, category, date.today())
    if result is None:
        raise HTTPException(status_code=404, detail="No chart readings for this category yet")
    return result


@router.get("/charts/market", response_model=CategoryMarket)
async def market(
    category: str = Query(..., max_length=60), current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db),
) -> CategoryMarket:
    """One department's best-selling list on every marketplace of this market, side by side, with the market analysis."""
    if not valid_path(category):
        raise HTTPException(status_code=422, detail="Not a chart category")
    result = await category_market(db, category)
    if result is None:
        raise HTTPException(status_code=404, detail="No best-seller readings for this category yet")
    return result
