"""The Deals page (app/deals.py), from data already collected:
  products     competitor discounts on the client's own products: the Google Shopping readings of the products they follow, and the Amazon
               search results for each catalogue product's phrase
  outside      deals with demand behind them outside the catalogue: the Amazon results for the client's market ideas, and the Best Sellers
               charts of their industries. Only the client's own ideas and industries choose what is shown. A chart product's deal label is
               read from its newest Amazon result whichever phrase found it (another client's, possibly): only the label is used, never the
               phrase, which must not be shown."""

from collections import defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import load_only
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.bestsellers import charts_for
from app.deals import PER_PRODUCT, action, amazon_deals, chart_deals, google_discounts, idea_deals, idea_industry, key_deal, rank_outside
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
    image_url: str | None = None  # shown from the seller's own image server; the page falls back to a placeholder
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


class OutsideDeal(Deal):
    source: str  # amazon | best_sellers
    asin: str
    where: str  # the market idea's Amazon results, or the chart
    demand: str  # what shows demand behind the deal
    rising: bool  # bought more than at the check before, or climbing the chart
    category: str | None = None  # the client's industry: the chart's, or the one the market idea comes from (None: in none of them now)


class DealsOut(BaseModel):
    currency: str | None
    followed: int  # products whose Google Shopping prices are followed
    amazon_checked: int  # catalogue products whose phrase has Amazon results
    products: list[ProductDeals]
    ideas_checked: int  # market ideas whose phrase has Amazon results
    charts_checked: int  # Best Sellers charts of the client's industries
    outside: list[OutsideDeal]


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
        days[r.phrase][r.captured_on].append({"asin": r.asin, "title": r.title, "price": r.price, "special_offers": r.special_offers, "image_url": r.image_url,
                                              "bought_past_month": r.bought_past_month, "best_seller": r.best_seller})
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
    columns = (Product.id, Product.name, Product.price, Product.status, Product.sku, Product.external_id, Product.attributes)
    everything = (await db.execute(select(Product).options(load_only(*columns)))).scalars().all()  # not the embeddings or descriptions
    products = [p for p in everything if p.status != WATCH_STATUS]
    trackings = {t.product_id: t for t in (await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))).scalars()}
    phrase_of = {p.id: search_keyword(p) for p in products}
    ideas = {ph for p in everything if p.status == WATCH_STATUS and (ph := search_keyword(p))} - set(phrase_of.values())
    amazon = await _amazon(db, {ph for ph in phrase_of.values() if ph} | ideas)

    out: list[ProductDeals] = []
    readings: dict[tuple, list[dict]] = {}  # products following the same phrase in the same market share one reading
    for product in products:
        found = []
        if (tracking := trackings.get(product.id)) is not None:
            market = (tracking.keyword, tracking.location_code, tracking.language_code)
            if market not in readings:
                readings[market] = await _google(db, tracking)
            found = list(readings[market])
        if (snapshot := amazon.get(phrase_of[product.id])) is not None:
            newest, previous, latest = snapshot
            own = {x for x in (product.external_id, product.sku) if x}  # the client's own Amazon listing is not a competitor
            found += [{**d, "seen_on": newest} for d in amazon_deals(previous, latest, own)]
        if not found:
            continue
        found.sort(key=lambda d: -(d["pct"] or 0))
        own_price = float(product.price) if product.price is not None else None
        shown = found[:PER_PRODUCT]
        if (key := key_deal(found, org.currency)) not in shown:
            shown = shown[:-1] + [key]  # the deal the advice is about is always on the card
        out.append(ProductDeals(product_id=str(product.id), name=product.name, own_price=own_price, deals=[Deal(**d) for d in shown],
                                action=action(found, own_price, org.currency)))
    out.sort(key=lambda p: -(p.deals[0].pct or 0))

    catalog_asins = {x for p in products for x in (p.external_id, p.sku) if x}
    industry_of: dict[str, str | None] = {}  # {idea phrase: its industry}; two ideas with one phrase: the first
    for p in everything:
        if p.status == WATCH_STATUS and (ph := search_keyword(p)) in ideas:
            industry_of.setdefault(ph, idea_industry(p.name, list(org.industries or [])))
    outside = [{**d, "seen_on": amazon[ph][0], "category": industry_of.get(ph)}
               for ph in ideas if ph in amazon for d in idea_deals(ph, amazon[ph][1], amazon[ph][2], catalog_asins)]
    charts = await charts_for(db, list(org.industries)) if org.industries else []
    labels = await _labels(db, {i.asin for c in charts for i in c.items})
    outside += [{**d, "seen_on": chart.captured_on, "category": chart.industry} for chart in charts for d in chart_deals(chart, labels, catalog_asins)]
    return DealsOut(currency=org.currency, followed=len(trackings), amazon_checked=sum(1 for p in products if phrase_of[p.id] in amazon), products=out,
                    ideas_checked=sum(1 for ph in ideas if ph in amazon), charts_checked=len(charts), outside=[OutsideDeal(**d) for d in rank_outside(outside)])


async def _labels(db: AsyncSession, asins: set[str]) -> dict[str, list[str]]:
    """{asin: the deal labels of its newest Amazon result} for chart products that showed up in an Amazon search lately."""
    snap = AmazonListingSnapshot
    rows = (await db.execute(select(snap.asin, snap.special_offers).where(snap.asin.in_(asins), snap.captured_on >= date.today() - timedelta(days=AMAZON_DAYS))
                             .order_by(snap.captured_on.desc(), func.cardinality(snap.special_offers).desc(), snap.phrase))).all() if asins else []
    out: dict[str, list[str]] = {}
    for asin, offers in rows:
        out.setdefault(asin, offers)
    return out
