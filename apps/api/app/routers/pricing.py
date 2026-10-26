"""Competitor pricing — where a product's price sits among similar offers on Google Shopping.

GET    /products/{id}/price-position   the latest comparison (any signed-in user)
GET    /products/{id}/store-matches    the approved competitor stores' products closest to it (Firecrawl, app/competitor_stores.py)
POST   /products/{id}/price-tracking   start following the product's market (editors)
DELETE /products/{id}/price-tracking   stop

Advisory only: nothing here ever changes a price. Readings come from the shared cache
(app/tasks/price_checks.py); the comparison with the client's own price is computed here,
on each read, so it never goes stale against an edited price (app/price_position.py).
"""

import statistics
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.competitor_stores import store_matches
from app.config import settings
from app.connectors.dataforseo_merchant import MerchantAPIError, MerchantNotConfiguredError
from app.db import get_db
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import MerchantSearchPrice, Organization, Product, ProductPriceTracking
from app.price_position import MIN_OFFERS, closest_matches, median_change, summarize, usable_offers
from app.pricing_markets import market_for
from app.tasks.price_checks import PriceCheckLimitError, ensure_reading

router = APIRouter(prefix="/products", tags=["pricing"])

HISTORY_READINGS = 26  # about six months of weekly readings
CHEAPEST_SHOWN = 10


class StoreMatch(BaseModel):
    domain: str
    title: str | None
    url: str | None
    price: float | None
    compare_at_price: float | None
    currency: str | None  # None for a Shopify store (its product list carries no currency): the market's currency
    availability: str | None
    image_url: str | None
    captured_on: str
    previous_price: float | None
    previous_availability: str | None
    previous_on: str | None
    match: float  # share of the product's title words in the store product's title


def _store_match(m: dict) -> StoreMatch:
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    return StoreMatch(domain=m["domain"], title=m["title"], url=m["url"], price=num(m["price"]), compare_at_price=num(m["compare_at_price"]),
                      currency=m["currency"], availability=m["availability"], image_url=m["image_url"], captured_on=str(m["captured_on"]),
                      previous_price=num(m["previous_price"]), previous_availability=m["previous_availability"],
                      previous_on=str(m["previous_on"]) if m["previous_on"] else None, match=m["match"])


class PricePositionResponse(BaseModel):
    state: Literal["unavailable", "not_tracked", "waiting", "failed", "insufficient", "ready"]
    country: str
    currency: str
    keyword: str | None = None
    message: str | None = None
    tracked: bool = False
    tracked_count: int = 0
    tracked_limit: int
    checked_at: datetime | None = None
    market: dict | None = None  # band, counts, confidence — see price_position.summarize
    own: dict | None = None  # the client's price against the band
    own_note: str | None = None  # no_price | currency_mismatch
    closest_matches: list[dict] = []
    cheapest_offers: list[dict] = []
    history: list[dict] = []  # [{at, median, offers_used}] oldest first
    change_30d: dict | None = None
    change_90d: dict | None = None


async def _product(db: AsyncSession, product_id: uuid.UUID) -> Product:
    product = await db.get(Product, product_id)
    if product is None or product.status == WATCH_STATUS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


async def _tracked_count(db: AsyncSession) -> int:
    return await db.scalar(
        select(func.count()).select_from(ProductPriceTracking).where(ProductPriceTracking.status == "active")
    ) or 0


async def _build(db: AsyncSession, product: Product, org: Organization, tracked_count: int | None = None) -> PricePositionResponse:
    """`tracked_count`: the caller already has it (the product insights build this for every product: one count, not one per product)."""
    market = market_for(org.country)
    base = dict(country=org.country, currency=org.currency, tracked_limit=settings.price_tracked_products_per_org,
                tracked_count=await _tracked_count(db) if tracked_count is None else tracked_count)
    if market is None:
        return PricePositionResponse(
            state="unavailable", message=f"Price comparison isn't available for {org.country} yet.", **base
        )
    tracking = await db.get(ProductPriceTracking, product.id)
    if tracking is None or tracking.status != "active":
        return PricePositionResponse(state="not_tracked", keyword=search_keyword(product), **base)

    base.update(tracked=True, keyword=tracking.keyword)
    readings = (
        await db.execute(
            select(MerchantSearchPrice)
            .where(
                MerchantSearchPrice.keyword == tracking.keyword,
                MerchantSearchPrice.location_code == tracking.location_code,
                MerchantSearchPrice.language_code == tracking.language_code,
                MerchantSearchPrice.status == "done",
            )
            .order_by(MerchantSearchPrice.captured_at.desc())
            .limit(HISTORY_READINGS)
        )
    ).scalars().all()
    if not readings:
        latest = await db.scalar(
            select(MerchantSearchPrice)
            .where(
                MerchantSearchPrice.keyword == tracking.keyword,
                MerchantSearchPrice.location_code == tracking.location_code,
                MerchantSearchPrice.language_code == tracking.language_code,
            )
            .order_by(MerchantSearchPrice.created_at.desc())
            .limit(1)
        )
        if latest is not None and latest.status == "failed":
            return PricePositionResponse(state="failed", message=latest.error or "The price search failed.", **base)
        return PricePositionResponse(state="waiting", message="Reading the market. This takes about a minute.", **base)

    latest = readings[0]
    own_price = float(product.price) if product.price is not None else None
    summary = summarize(latest.offers or [], own_price, org.currency)
    history = []
    for reading in reversed(readings):  # oldest first
        _, kept, _ = usable_offers(reading.offers or [])
        if len(kept) >= MIN_OFFERS:
            history.append({"at": reading.captured_at, "median": statistics.median(o["price"] for o in kept), "offers_used": len(kept)})
    series = [(h["at"], h["median"]) for h in history]
    out = PricePositionResponse(
        state=summary["state"], checked_at=latest.captured_at, history=history,
        change_30d=median_change(series, 30), change_90d=median_change(series, 90), **base,
    )
    if summary["state"] == "insufficient":
        out.message = f"Only {summary['offers_total']} priced offers found for this product, not enough to compare."
        return out
    _, kept, _ = usable_offers(latest.offers or [])
    out.market, out.own, out.own_note = summary["market"], summary["own"], summary["own_note"]
    out.closest_matches = closest_matches(product.name, kept)
    out.cheapest_offers = [
        {"seller": o.get("seller"), "price": o["price"], "title": o["title"], "url": o.get("url")}
        for o in sorted(kept, key=lambda o: o["price"])[:CHEAPEST_SHOWN]
    ]
    return out


@router.get("/{product_id}/price-position", response_model=PricePositionResponse)
async def get_price_position(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PricePositionResponse:
    product = await _product(db, product_id)
    org = await db.get(Organization, current_user.organization_id)
    return await _build(db, product, org)


@router.get("/{product_id}/store-matches", response_model=list[StoreMatch])
async def get_store_matches(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[StoreMatch]:
    """Competitor store products whose titles hold most of this product's title words, best first, from the stores' own pages."""
    product = await _product(db, product_id)
    return [_store_match(m) for m in await store_matches(db, product.name, limit=5)]


@router.post("/{product_id}/price-tracking", response_model=PricePositionResponse)
async def start_price_tracking(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> PricePositionResponse:
    if not settings.competitor_pricing_enabled:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Competitor pricing is switched off.")
    product = await _product(db, product_id)
    org = await db.get(Organization, current_user.organization_id)
    market = market_for(org.country)
    if market is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Price comparison isn't available for {org.country} yet.")
    keyword = search_keyword(product)
    if not keyword:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This product has no name to search for.")

    tracking = await db.get(ProductPriceTracking, product_id)
    if (tracking is None or tracking.status != "active") and await _tracked_count(db) >= settings.price_tracked_products_per_org:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You can follow prices for up to {settings.price_tracked_products_per_org} products. Stop following one first.",
        )
    try:
        await ensure_reading(db, keyword, market.location_code, market.language_code, 7)
    except MerchantNotConfiguredError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except MerchantAPIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc
    except PriceCheckLimitError:
        pass  # followed anyway; the hourly planner posts the search when the limit allows

    if tracking is None:
        db.add(ProductPriceTracking(
            product_id=product_id, organization_id=current_user.organization_id, keyword=keyword,
            location_code=market.location_code, language_code=market.language_code, currency=market.currency,
        ))
    else:
        tracking.status, tracking.keyword = "active", keyword
        tracking.location_code, tracking.language_code, tracking.currency = market.location_code, market.language_code, market.currency
    await db.flush()
    response = await _build(db, product, org)  # built before the commit: a commit clears the tenant setting
    await db.commit()
    return response


@router.delete("/{product_id}/price-tracking", status_code=status.HTTP_204_NO_CONTENT)
async def stop_price_tracking(
    product_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    await _product(db, product_id)
    tracking = await db.get(ProductPriceTracking, product_id)
    if tracking is not None:
        await db.delete(tracking)
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
