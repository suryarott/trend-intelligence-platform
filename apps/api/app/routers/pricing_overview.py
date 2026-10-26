"""Competitor pricing, whole-catalogue view (phase 2 of docs/COMPETITOR_PRICING_PLAN.md).

GET  /pricing/overview                   one row per product the client follows: their price against the market band, position, 30-day move
GET  /pricing/overview.csv               the same as a spreadsheet
GET  /pricing/events                     what changed in the market (undercut, typical price moved, cheapest competitor gone, market lost)
POST /pricing/events/{id}/acknowledge    stop highlighting one
GET  /pricing/competitor-stores          this week at the competitor stores that matter to the client (Firecrawl, app/competitor_stores.py)

The numbers are the ones on each product's price card (app/routers/pricing.py, app/price_position.py), computed here for all products
with a handful of queries instead of three per product. Advisory only: nothing here changes a price. Tenant-scoped by row-level security;
the market readings are public data shared between clients and are read only for the phrases this client follows.
"""

import csv
import io
import statistics
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.competitor_stores import approved_stores, store_matches, store_week
from app.config import settings
from app.csv_safe import cell
from app.db import get_db
from app.market_watchlist import WATCH_STATUS
from app.models import BusinessProfile, MerchantSearchPrice, Organization, PriceEvent, Product, ProductPriceTracking
from app.routers.admin_stores import store_domain
from app.price_position import MIN_OFFERS, median_change, summarize, usable_offers
from app.pricing_markets import market_for

router = APIRouter(prefix="/pricing", tags=["pricing"])

READINGS_PER_PHRASE = 6  # about six weeks of weekly readings: enough for the 30-day move
EVENT_SHOW_DAYS = 45
MAX_EVENTS = 100


class OverviewRow(BaseModel):
    product_id: uuid.UUID
    name: str
    sku: str | None
    keyword: str
    own_price: float | None
    currency: str
    state: Literal["ready", "waiting", "failed", "insufficient"]
    message: str | None = None
    checked_at: datetime | None = None
    low: float | None = None
    p25: float | None = None
    median: float | None = None
    p75: float | None = None
    high: float | None = None
    index: float | None = None  # your price / the typical price
    position: Literal["low", "typical", "high"] | None = None  # against the 25th to 75th percentile band
    cheaper_than_pct: int | None = None  # share of the offers that cost more than yours
    own_note: str | None = None  # no_price | currency_mismatch
    confidence: str | None = None
    offers_used: int | None = None
    sellers: int | None = None
    cheapest_seller: str | None = None
    cheapest_price: float | None = None
    change_30d_pct: float | None = None  # the typical price over the last 30 days
    new_events: int = 0


class NotFollowedProduct(BaseModel):
    product_id: uuid.UUID
    name: str


class Overview(BaseModel):
    available: bool  # the client's market has price comparison switched on
    country: str
    currency: str
    message: str | None = None
    tracked: int
    tracked_limit: int
    not_followed: int  # products of the client that are not followed yet
    not_followed_products: list[NotFollowedProduct] = Field(default_factory=list)  # products offered by the bulk follow action
    rows: list[OverviewRow]


class PriceEventOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    kind: str
    headline: str
    details: dict
    created_at: datetime
    acknowledged: bool


def _gap(row: OverviewRow) -> float:
    return abs(row.index - 1) if row.index is not None else -1.0


SORTS = {
    "gap": lambda rows: sorted(rows, key=lambda r: (-_gap(r), r.name.casefold())),  # the products furthest from the typical price first
    "name": lambda rows: sorted(rows, key=lambda r: r.name.casefold()),
    "change": lambda rows: sorted(rows, key=lambda r: (r.change_30d_pct is None, -abs(r.change_30d_pct or 0), r.name.casefold())),
}


async def _readings(db: AsyncSession, keys: list[tuple]) -> dict[tuple, list[MerchantSearchPrice]]:
    """{(phrase, location, language): its newest READINGS_PER_PHRASE finished readings, newest first}, in one query."""
    if not keys:
        return {}
    rank = func.row_number().over(
        partition_by=(MerchantSearchPrice.keyword, MerchantSearchPrice.location_code, MerchantSearchPrice.language_code),
        order_by=MerchantSearchPrice.captured_at.desc(),
    ).label("n")
    ranked = (
        select(MerchantSearchPrice.id, rank)
        .where(
            MerchantSearchPrice.status == "done",
            tuple_(MerchantSearchPrice.keyword, MerchantSearchPrice.location_code, MerchantSearchPrice.language_code).in_(keys),
        )
        .subquery()
    )
    rows = (
        await db.execute(
            select(MerchantSearchPrice).join(ranked, ranked.c.id == MerchantSearchPrice.id).where(ranked.c.n <= READINGS_PER_PHRASE)
            .order_by(MerchantSearchPrice.captured_at.desc())
        )
    ).scalars().all()
    out: dict[tuple, list[MerchantSearchPrice]] = {}
    for r in rows:
        out.setdefault((r.keyword, r.location_code, r.language_code), []).append(r)
    return out


async def _unfinished(db: AsyncSession, keys: list[tuple]) -> dict[tuple, MerchantSearchPrice]:
    """For phrases with no finished reading: their newest reading of any kind (pending or failed)."""
    if not keys:
        return {}
    rows = (
        await db.execute(
            select(MerchantSearchPrice)
            .where(tuple_(MerchantSearchPrice.keyword, MerchantSearchPrice.location_code, MerchantSearchPrice.language_code).in_(keys))
            .order_by(MerchantSearchPrice.created_at.desc())
        )
    ).scalars().all()
    out: dict[tuple, MerchantSearchPrice] = {}
    for r in rows:
        out.setdefault((r.keyword, r.location_code, r.language_code), r)
    return out


async def build_overview(db: AsyncSession, org: Organization) -> Overview:
    market = market_for(org.country)
    base = dict(country=org.country, currency=org.currency, tracked_limit=settings.price_tracked_products_per_org)
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
    if market is None:
        return Overview(
            available=False,
            message=f"Price comparison isn't available for {org.country} yet.",
            tracked=0,
            not_followed=len(products),
            not_followed_products=[NotFollowedProduct(product_id=p.id, name=p.name) for p in products],
            rows=[],
            **base,
        )
    trackings = {t.product_id: t for t in (await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))).scalars()}
    by_id = {p.id: p for p in products}
    followed = [(by_id[pid], t) for pid, t in trackings.items() if pid in by_id]
    keys = list({(t.keyword, t.location_code, t.language_code) for _, t in followed})
    readings = await _readings(db, keys)
    unfinished = await _unfinished(db, [k for k in keys if k not in readings])
    since = datetime.now(timezone.utc) - timedelta(days=EVENT_SHOW_DAYS)
    new_events = dict((await db.execute(
        select(PriceEvent.product_id, func.count()).where(PriceEvent.acknowledged_at.is_(None), PriceEvent.created_at >= since).group_by(PriceEvent.product_id)
    )).all())

    rows: list[OverviewRow] = []
    for product, tracking in followed:
        key = (tracking.keyword, tracking.location_code, tracking.language_code)
        own = float(product.price) if product.price is not None else None
        row = dict(product_id=product.id, name=product.name, sku=product.sku, keyword=tracking.keyword, own_price=own,
                   currency=org.currency, new_events=new_events.get(product.id, 0))
        mine = readings.get(key)
        if not mine:
            latest = unfinished.get(key)
            if latest is not None and latest.status == "failed":
                rows.append(OverviewRow(state="failed", message=latest.error or "The price search failed.", **row))
            else:
                rows.append(OverviewRow(state="waiting", message="Reading the market. This takes about a minute.", **row))
            continue
        latest = mine[0]
        summary = summarize(latest.offers or [], own, org.currency)
        if summary["state"] != "ready":
            rows.append(OverviewRow(
                state="insufficient", checked_at=latest.captured_at,
                message=f"Only {summary['offers_total']} priced offers found, not enough to compare.", **row,
            ))
            continue
        series = []
        for reading in reversed(mine):  # oldest first
            _, kept, _ = usable_offers(reading.offers or [])
            if len(kept) >= MIN_OFFERS:
                series.append((reading.captured_at, statistics.median(o["price"] for o in kept)))
        change = median_change(series, 30)
        m, o = summary["market"], summary["own"]
        cheapest = min(usable_offers(latest.offers or [])[1], key=lambda x: x["price"])
        rows.append(OverviewRow(
            state="ready", checked_at=latest.captured_at, low=m["min"], p25=m["p25"], median=m["median"], p75=m["p75"], high=m["max"],
            index=o["index"] if o else None, position=o["position"] if o else None, cheaper_than_pct=o["cheaper_than_pct"] if o else None,
            own_note=summary["own_note"], confidence=m["confidence"], offers_used=m["offers_used"], sellers=m["sellers"],
            cheapest_seller=m["cheapest_seller"], cheapest_price=cheapest["price"], change_30d_pct=change["pct"] if change else None, **row,
        ))
    not_followed_products = [
        NotFollowedProduct(product_id=product.id, name=product.name)
        for product in products
        if product.id not in trackings
    ]
    return Overview(
        available=True,
        tracked=len(followed),
        not_followed=len(not_followed_products),
        not_followed_products=not_followed_products,
        rows=rows,
        **base,
    )


STORE_CARD_PRODUCTS = 20  # followed products whose matches pick the stores on the card. ponytail: one match query each, cap it


class StoreWeek(BaseModel):
    stores: list[str]
    new_products: list[dict]
    price_moves: list[dict]
    stockouts: list[dict]


@router.get("/competitor-stores", response_model=StoreWeek)
async def competitor_stores(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StoreWeek:
    """The approved stores the client named as competitors, plus those selling products closest to the ones it follows, and what changed
    there this week."""
    approved = await approved_stores(db)
    profile = await db.get(BusinessProfile, current_user.organization_id)
    domains = {d for d in map(store_domain, (profile.competitors if profile else None) or []) if d in approved}
    followed = (await db.execute(
        select(Product.name).join(ProductPriceTracking, ProductPriceTracking.product_id == Product.id).where(ProductPriceTracking.status == "active")
        .limit(STORE_CARD_PRODUCTS))).scalars().all()
    for name in followed:
        domains |= {m["domain"] for m in await store_matches(db, name, domains=list(approved), limit=3)}
    return StoreWeek(**await store_week(db, sorted(domains)))


@router.get("/overview", response_model=Overview)
async def pricing_overview(
    position: Literal["low", "typical", "high"] | None = Query(None, description="Only products whose price is below, within or above the typical range"),
    sort: Literal["gap", "name", "change"] = Query("gap"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Overview:
    org = await db.get(Organization, current_user.organization_id)
    out = await build_overview(db, org)
    rows = [r for r in out.rows if position is None or r.position == position]
    out.rows = SORTS[sort](rows)
    return out


@router.get("/overview.csv")
async def pricing_overview_csv(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    org = await db.get(Organization, current_user.organization_id)
    out = await build_overview(db, org)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "SKU", "Product", "Search phrase", "Your price", "Currency", "Where you sit", "Cheaper than % of offers", "Typical price (median)",
        "Typical range low (25th)", "Typical range high (75th)", "Lowest offer", "Highest offer", "Price index", "Typical price, last 30 days %",
        "Offers used", "Sellers", "Confidence", "Cheapest seller", "Cheapest price", "Last checked", "Note",
    ])
    where = {"low": "below the typical range", "typical": "within the typical range", "high": "above the typical range"}
    for r in SORTS["gap"](out.rows):
        note = r.message or {"no_price": "Add your price to compare", "currency_mismatch": "Your price is in another currency"}.get(r.own_note or "", "")
        writer.writerow([cell(c) for c in [
            r.sku, r.name, r.keyword, r.own_price, r.currency, where.get(r.position or "", ""), r.cheaper_than_pct, r.median, r.p25, r.p75, r.low, r.high,
            r.index, r.change_30d_pct, r.offers_used, r.sellers, r.confidence, r.cheapest_seller, r.cheapest_price,
            r.checked_at.date().isoformat() if r.checked_at else "", note,
        ]])
    return Response(
        content="﻿" + buffer.getvalue(),  # the BOM makes Excel read accents correctly
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="price-position-{date.today().isoformat()}.csv"'},
    )


@router.get("/events", response_model=list[PriceEventOut])
async def list_price_events(
    include_acknowledged: bool = Query(False),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[PriceEventOut]:
    query = (
        select(PriceEvent, Product.name)
        .join(Product, Product.id == PriceEvent.product_id)
        .where(PriceEvent.created_at >= datetime.now(timezone.utc) - timedelta(days=EVENT_SHOW_DAYS))
        .order_by(PriceEvent.created_at.desc())
        .limit(MAX_EVENTS)
    )
    if not include_acknowledged:
        query = query.where(PriceEvent.acknowledged_at.is_(None))
    return [
        PriceEventOut(
            id=e.id, product_id=e.product_id, product_name=name, kind=e.kind, headline=e.headline, details=e.details or {},
            created_at=e.created_at, acknowledged=e.acknowledged_at is not None,
        )
        for e, name in (await db.execute(query)).all()
    ]


@router.post("/events/{event_id}/acknowledge", status_code=status.HTTP_204_NO_CONTENT)
async def acknowledge_price_event(
    event_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> None:
    event = await db.get(PriceEvent, event_id)
    if event is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    if event.acknowledged_at is None:
        event.acknowledged_at = datetime.now(timezone.utc)
        await db.commit()
