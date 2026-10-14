"""§12-14 Trends, plus §26/§27.8-27.9's All Trends Explorer and Relevant
Trends screens (Sprint 8).

Trends themselves are platform-wide, not tenant data (app/models.py's
module docstring) — any authenticated user from any org can read any
trend, and get_current_user() is required only to gate anonymous access
(its set_tenant() call is a no-op for the `trends` table's own queries).
But list_trends()'s `relevant` flag and get_relevant_trends() both read
TrendRelevanceScore/Opportunity, which ARE RLS-protected — those queries
are correctly scoped to the caller's own org by RLS, not by an explicit
WHERE organization_id here.
"""

from collections import defaultdict
from datetime import datetime
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import (
    KeywordMarketTrend,
    Opportunity,
    Product,
    RawSignal,
    Trend,
    TrendAlias,
    TrendProductMapping,
    TrendRelevanceScore,
)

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
    # Legacy score-presence flag; product-fit UI should use the explicit
    # mappings below because scores may include industry watchlist ideas.
    relevant: bool = False
    # §27.8's "Strength" column — this org's most recently computed
    # TrendStrength (§18) for the trend, null until score_trend_relevance
    # has run for this (trend, org) pair. TrendStrength is per-org, not a
    # platform-wide number, even on this platform-wide-trend screen — see
    # list_trends() for how the latest value per trend is picked.
    trend_strength: float | None = None
    matched_catalog_products: list[str] = Field(default_factory=list)
    suggested_products: list[str] = Field(default_factory=list)

    class Config:
        from_attributes = True


class SignalResponse(BaseModel):
    id: uuid.UUID
    source: str
    raw_text: str
    language: str | None
    engagement: int | None
    # Migration 0037 evidence — null for sources/rows that don't have it.
    url: str | None = None
    published_at: datetime | None = None
    ingested_at: datetime | None = None
    query: str | None = None
    metrics: dict | None = None

    class Config:
        from_attributes = True


class MappedProductResponse(BaseModel):
    product_id: uuid.UUID
    product_name: str
    match_score: float
    in_catalogue: bool = True  # False = one of the client's market ideas (app/market_watchlist.py)


class TrendDetailResponse(TrendResponse):
    signals: list[SignalResponse]
    aliases: list[str]
    # §17 exit criteria: a mapped product/trend pair appears on Trend
    # Detail too, not just Product Detail. RLS on trend_product_mapping
    # means this naturally scopes to the caller's own org's products —
    # never another org's, even though the trend itself is platform-wide.
    mapped_products: list[MappedProductResponse]


class RelevantTrendResponse(BaseModel):
    """One opportunity with the caller's matching catalog items and market ideas.
    """

    trend_id: uuid.UUID
    trend_name: str
    trend_type: list[str] | None
    lifecycle_stage: str | None
    trend_strength: float
    client_relevance: float
    opportunity: float | None
    confidence: float | None
    action: str
    opportunity_status: str
    # Opportunity's own primary key — Trend Detail (§27.10) needs this to
    # call POST /opportunities/{id}/act|dismiss; trend_id alone isn't
    # enough since that's a foreign key here, not the row's own id.
    opportunity_id: uuid.UUID
    matched_catalog_products: list[str]
    suggested_products: list[str]

    class Config:
        from_attributes = True


@router.get("", response_model=list[TrendResponse])
async def list_trends(
    response: Response,
    trend_type: str | None = Query(None, description="§27.8 Filters: Type[v] — matches any element"),
    category: str | None = Query(None, description="§27.8 Filters: Category[v] — matches any element"),
    lifecycle_stage: str | None = Query(None, description="§27.8 Filters: Lifecycle[v]"),
    search: str | None = Query(None, description="§27.8 Filters: Search — case-insensitive name match"),
    limit: int = Query(200, ge=1, le=1000, description="Page size — platform-wide table, unbounded queries measured at 1776ms p95 at 5k rows"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[TrendResponse]:
    # A merged trend was absorbed into another (or retired as junk): it is not a trend to browse.
    query = select(Trend).where(Trend.status != "merged")
    if trend_type:
        query = query.where(Trend.trend_type.any(trend_type))
    if category:
        query = query.where(Trend.category.any(category))
    if lifecycle_stage:
        query = query.where(Trend.lifecycle_stage == lifecycle_stage)
    if search:
        query = query.where(Trend.name.ilike(f"%{search}%"))

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    response.headers["X-Total-Count"] = str(total)

    trends = (
        await db.execute(query.order_by(Trend.signal_count.desc()).offset(offset).limit(limit))
    ).scalars().all()

    trend_ids = [trend.id for trend in trends]
    catalog_by_trend: dict[uuid.UUID, list[str]] = defaultdict(list)
    ideas_by_trend: dict[uuid.UUID, list[str]] = defaultdict(list)
    if trend_ids:
        mapping_rows = (
            await db.execute(
                select(TrendProductMapping.trend_id, Product.name, Product.status)
                .join(Product, Product.id == TrendProductMapping.product_id)
                .where(
                    TrendProductMapping.organization_id == current_user.organization_id,
                    TrendProductMapping.trend_id.in_(trend_ids),
                    Product.status.in_(("active", WATCH_STATUS)),
                )
                .order_by(TrendProductMapping.match_score.desc())
            )
        ).all()
        for trend_id, product_name, product_status in mapping_rows:
            bucket = catalog_by_trend if product_status == "active" else ideas_by_trend
            if product_name not in bucket[trend_id]:
                bucket[trend_id].append(product_name)

    # TrendRelevanceScore is RLS-protected (unlike `trends`) — this
    # naturally scopes to the caller's own org, no explicit WHERE needed.
    # Ordered oldest-first so the dict-build below ends up holding each
    # trend's MOST RECENT strength (dedup_trends/score_trend_relevance can
    # leave more than one historical row per trend — see that table's
    # docstring on why it's append-only, not upsert-in-place).
    score_rows = (
        await db.execute(select(TrendRelevanceScore.trend_id, TrendRelevanceScore.trend_strength).order_by(TrendRelevanceScore.computed_at))
    ).all()
    strength_by_trend = {trend_id: strength for trend_id, strength in score_rows}

    return [
        TrendResponse(
            **TrendResponse.model_validate(t).model_dump(
                exclude={
                    "relevant",
                    "trend_strength",
                    "matched_catalog_products",
                    "suggested_products",
                }
            ),
            relevant=t.id in strength_by_trend,
            trend_strength=strength_by_trend.get(t.id),
            matched_catalog_products=catalog_by_trend[t.id],
            suggested_products=ideas_by_trend[t.id],
        )
        for t in trends
    ]


@router.get("/relevant", response_model=list[RelevantTrendResponse])
async def get_relevant_trends(
    response: Response,
    action: str | None = Query(None, description="§27.9 Filters: Action[v]"),
    lifecycle_stage: str | None = Query(None, description="§27.9 Filters: Lifecycle[v]"),
    limit: int = Query(200, ge=1, le=1000, description="Page size"),
    offset: int = Query(0, ge=0, description="Pagination offset"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[RelevantTrendResponse]:
    """§27.9 — sorted by Opportunity desc per the wireframe's default
    "Sort: Opportunity". Excludes only `status == 'dismissed'`: a
    dismissed opportunity is "no longer relevant to act on" (BR-008 treats
    it the same way for alerting) and should disappear from this screen
    too, but an already-`acted` one still belongs here — the client is
    mid-execution on it, not done with it.
    """
    query = (
        select(
            Opportunity.trend_id,
            Trend.name,
            Trend.trend_type,
            TrendRelevanceScore.lifecycle_stage,
            TrendRelevanceScore.trend_strength,
            TrendRelevanceScore.client_relevance,
            TrendRelevanceScore.opportunity,
            TrendRelevanceScore.confidence,
            Opportunity.action,
            Opportunity.status,
            Opportunity.id,
        )
        .join(Trend, Trend.id == Opportunity.trend_id)
        .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
        .where(Opportunity.status.not_in(("dismissed", "expired")))
    )
    if action:
        query = query.where(Opportunity.action == action)
    if lifecycle_stage:
        query = query.where(TrendRelevanceScore.lifecycle_stage == lifecycle_stage)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    response.headers["X-Total-Count"] = str(total)

    rows = (
        await db.execute(query.order_by(TrendRelevanceScore.opportunity.desc()).offset(offset).limit(limit))
    ).all()
    trend_ids = [row[0] for row in rows]
    catalog_products: dict[uuid.UUID, set[str]] = defaultdict(set)
    suggested_products: dict[uuid.UUID, set[str]] = defaultdict(set)
    if trend_ids:
        mapped_rows = (
            await db.execute(
                select(TrendProductMapping.trend_id, Product.name, Product.status)
                .join(Product, Product.id == TrendProductMapping.product_id)
                .where(
                    TrendProductMapping.trend_id.in_(trend_ids),
                    Product.status.in_(("active", WATCH_STATUS)),
                )
            )
        ).all()
        for trend_id, product_name, product_status in mapped_rows:
            target = catalog_products if product_status == "active" else suggested_products
            target[trend_id].add(product_name)
    return [
        RelevantTrendResponse(
            trend_id=r[0],
            trend_name=r[1],
            trend_type=r[2],
            lifecycle_stage=r[3],
            trend_strength=r[4],
            client_relevance=r[5],
            opportunity=r[6],
            confidence=r[7],
            action=r[8],
            opportunity_status=r[9],
            opportunity_id=r[10],
            matched_catalog_products=sorted(catalog_products[r[0]]),
            suggested_products=sorted(suggested_products[r[0]]),
        )
        for r in rows
    ]


class ProductDemandTrend(BaseModel):
    product_id: uuid.UUID
    product_name: str
    keyword: str  # what was looked up on Google Trends
    read_as: str | None  # set when the exact phrase had too little data and a broader search was read instead
    score: float  # 0-100, 50 = flat
    direction: str | None  # rising | steady | falling
    momentum_4w: float | None
    momentum_12w: float | None
    yoy: float | None
    fetched_at: datetime
    curve: list[float]  # the last 26 weekly interest values (0-100), oldest first


CURVE_WEEKS = 26


@router.get("/your-products", response_model=list[ProductDemandTrend])
async def get_your_products_trends(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ProductDemandTrend]:
    """The client's own products with their Google Trends reading, strongest first. Always available once a
    product's reading exists, unlike /relevant, which waits for an outside trend to match a product."""
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
    by_keyword: dict[str, list[Product]] = {}
    for product in products:
        keyword = search_keyword(product)
        if keyword:
            by_keyword.setdefault(keyword, []).append(product)
    if not by_keyword:
        return []
    readings = (
        await db.execute(
            select(KeywordMarketTrend).where(
                KeywordMarketTrend.keyword.in_(list(by_keyword)),
                KeywordMarketTrend.status.in_(("ok", "broader")),
                KeywordMarketTrend.score.is_not(None),
            )
        )
    ).scalars()
    out: list[ProductDemandTrend] = []
    for reading in readings:
        metrics = reading.metrics or {}
        curve = [float(v) for _, v in (reading.series or [])][-CURVE_WEEKS:]
        for product in by_keyword[reading.keyword]:
            out.append(
                ProductDemandTrend(
                    product_id=product.id, product_name=product.name, keyword=reading.keyword,
                    read_as=metrics.get("read_as"), score=float(reading.score), direction=reading.direction,
                    momentum_4w=metrics.get("momentum_4w"), momentum_12w=metrics.get("momentum_12w"), yoy=metrics.get("yoy"),
                    fetched_at=reading.fetched_at, curve=curve,
                )
            )
    out.sort(key=lambda r: (-r.score, r.product_name))
    return out


@router.get("/{trend_id}", response_model=TrendDetailResponse)
async def get_trend(
    trend_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TrendDetailResponse:
    trend = await db.get(Trend, trend_id)
    if trend is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trend not found")
    # Newest evidence first, by when it was posted (else when it arrived).
    signals = (
        (
            await db.execute(
                select(RawSignal)
                .where(RawSignal.trend_id == trend_id)
                .order_by(func.coalesce(RawSignal.published_at, RawSignal.ingested_at).desc())
            )
        )
        .scalars()
        .all()
    )
    aliases = (await db.execute(select(TrendAlias).where(TrendAlias.trend_id == trend_id))).scalars().all()
    mappings = (
        (
            await db.execute(
                select(TrendProductMapping, Product.name, Product.status)
                .join(Product, Product.id == TrendProductMapping.product_id)
                .where(TrendProductMapping.trend_id == trend_id)
            )
        )
        .all()
    )
    direct_catalog_names = {name for _, name, product_status in mappings if product_status == "active"}
    return TrendDetailResponse(
        **TrendResponse.model_validate(trend).model_dump(
            exclude={"matched_catalog_products", "suggested_products"}
        ),
        matched_catalog_products=sorted(direct_catalog_names),
        suggested_products=sorted({name for _, name, product_status in mappings if product_status == WATCH_STATUS}),
        signals=[SignalResponse.model_validate(s) for s in signals],
        aliases=[a.alias_text for a in aliases],
        mapped_products=[
            MappedProductResponse(
                product_id=m.product_id, product_name=name, match_score=m.match_score, in_catalogue=status == "active"
            )
            for m, name, status in mappings
        ],
    )
