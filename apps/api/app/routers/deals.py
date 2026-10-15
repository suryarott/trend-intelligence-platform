"""The Deals page: competitor discounts on the client's own products (app/deals.py), from data already collected:
the Google Shopping readings of the products they follow, and the Amazon search results for each catalogue product's phrase."""

from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.deals import PER_PRODUCT, action, amazon_deals, google_discounts
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, MerchantSearchPrice, Organization, Product, ProductPriceTracking

router = APIRouter(prefix="/deals", tags=["deals"])
AMAZON_DAYS = 21  # Amazon results are read about weekly: the newest snapshot and the one before must fall in this window


class Deal(BaseModel):
    source: str  # google_shopping | amazon
    kind: str  # marked_down | price_cut | coupon | save | prime | deal
    seller: str | None
    title: str | None
    url: str | None
    price: float
    was_price: float | None
    deal_price: float | None
    pct: float | None
    label: str | None
    currency: str | None
    lasting: bool
    seen_on: date


class ProductDeals(BaseModel):
    product_id: str
    name: str
    own_price: float | None
    deals: list[Deal]
    action: str


class DealsOut(BaseModel):
    currency: str | None
    followed: int  # products whose Google Shopping prices are followed
    amazon_checked: int  # catalogue products whose phrase has Amazon results
    products: list[ProductDeals]


async def _google(db: AsyncSession, tracking: ProductPriceTracking) -> list[dict]:
    readings = (await db.execute(
        select(MerchantSearchPrice)
        .where(MerchantSearchPrice.keyword == tracking.keyword, MerchantSearchPrice.location_code == tracking.location_code,
               MerchantSearchPrice.language_code == tracking.language_code, MerchantSearchPrice.status == "done",
               MerchantSearchPrice.captured_at.is_not(None))
        .order_by(MerchantSearchPrice.captured_at.desc()).limit(2)
    )).scalars().all()
    if not readings:
        return []
    previous = readings[1].offers if len(readings) == 2 else None
    return [{**d, "seen_on": readings[0].captured_at.date()} for d in google_discounts(previous, readings[0].offers or [])]


async def _amazon(db: AsyncSession, phrases: set[str]) -> dict[str, list[dict]]:
    """{phrase: the deals in its newest Amazon snapshot}."""
    snap = AmazonListingSnapshot
    rows = (await db.execute(select(snap).where(snap.phrase.in_(phrases), snap.captured_on >= date.today() - timedelta(days=AMAZON_DAYS))
                             )).scalars().all() if phrases else []
    days: dict[str, dict[date, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        days[r.phrase][r.captured_on].append({"asin": r.asin, "title": r.title, "price": r.price, "special_offers": r.special_offers})
    out = {}
    for phrase, by_day in days.items():
        newest, *older = sorted(by_day, reverse=True)
        out[phrase] = (newest, by_day[older[0]] if older else [], by_day[newest])
    return out


@router.get("", response_model=DealsOut)
async def deals(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> DealsOut:
    org = await db.get(Organization, current_user.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
    trackings = {t.product_id: t for t in (await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))).scalars()}
    phrase_of = {p.id: search_keyword(p) for p in products}
    amazon = await _amazon(db, {ph for ph in phrase_of.values() if ph})

    out: list[ProductDeals] = []
    for product in products:
        found = await _google(db, trackings[product.id]) if product.id in trackings else []
        if (snapshot := amazon.get(phrase_of[product.id])) is not None:
            newest, previous, latest = snapshot
            own = {x for x in (product.external_id, product.sku) if x}  # the client's own Amazon listing is not a competitor
            found += [{**d, "seen_on": newest} for d in amazon_deals(previous, latest, own)]
        if not found:
            continue
        found.sort(key=lambda d: -(d["pct"] or 0))
        own_price = float(product.price) if product.price is not None else None
        out.append(ProductDeals(product_id=str(product.id), name=product.name, own_price=own_price, deals=[Deal(**d) for d in found[:PER_PRODUCT]],
                                action=action(found, own_price, org.currency)))
    out.sort(key=lambda p: -(p.deals[0].pct or 0))
    return DealsOut(currency=org.currency, followed=len(trackings), amazon_checked=sum(1 for p in products if phrase_of[p.id] in amazon), products=out)
