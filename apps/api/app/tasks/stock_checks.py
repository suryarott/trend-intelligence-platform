"""Competitor stock checks: for each followed product, look up the stock of the cheapest competitor listings of its newest price reading.

  plan_stock_checks_task   hourly: for every active tracking of every active organization, the LISTINGS_PER_PRODUCT cheapest competitor
                           listings of its newest finished reading (app/stock_checks.stock_listings); any not looked up in REFRESH_DAYS
                           (in that market) gets a DataForSEO product_info task. Cheap when nothing is due, which is almost always.
  poll_stock_checks_task   every 2 minutes: collect the finished lookups (each seller with its availability).

Like the price readings, a lookup is public market data shared by every client following the same phrase, so one paid call serves all.
Spend stops: the switches competitor_pricing_enabled and competitor_stock_checks_enabled, and stock_checks_per_day across all clients.
A listing sold by an approved competitor store (Firecrawl phase 2) is answered from that store's own product page, already read by the
store collector, instead (source 'firecrawl', no paid call).
The alert itself is raised with the other price events (app/tasks/price_events.py).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

from sqlalchemy import func, select

from app.competitor_stores import approved_stores, listing_title, seller_store, store_listings, store_matches
from app.config import settings
from app.connectors.dataforseo_merchant import MerchantAPI, parse_product_info
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.models import CompetitorStockCheck, MerchantSearchPrice, ProductPriceTracking
from app.org_status import active_organization_ids
from app.stock_checks import REFRESH_DAYS, stock_listings
from app.worker import celery_app

logger = logging.getLogger(__name__)


async def newest_reading(db, keyword: str, location_code: int, language_code: str) -> MerchantSearchPrice | None:
    return await db.scalar(
        select(MerchantSearchPrice)
        .where(MerchantSearchPrice.keyword == keyword, MerchantSearchPrice.location_code == location_code,
               MerchantSearchPrice.language_code == language_code, MerchantSearchPrice.status == "done")
        .order_by(MerchantSearchPrice.captured_at.desc().nulls_last())
        .limit(1)
    )


@celery_app.task(name="app.tasks.stock_checks.plan_stock_checks_task")
def plan_stock_checks_task() -> dict:
    return asyncio.run(plan_stock_checks())


@track_job("plan_stock_checks")
async def plan_stock_checks(api: MerchantAPI | None = None) -> dict:
    if not (settings.competitor_pricing_enabled and settings.competitor_stock_checks_enabled):
        return {"skipped": "competitor stock checks are switched off"}
    now = datetime.now(timezone.utc)
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
        posted_today = await db.scalar(select(func.count()).select_from(CompetitorStockCheck).where(  # paid lookups only: a store's page is free
            CompetitorStockCheck.posted_at >= now - timedelta(days=1), CompetitorStockCheck.source == "dataforseo"))
    wanted: dict[tuple, dict] = {}  # (listing, location, language) -> the listing and its phrase, across every client
    async with fresh_worker_session() as db:
        stores = await approved_stores(db)
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            for t in (await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))).scalars().all():
                reading = await newest_reading(db, t.keyword, t.location_code, t.language_code)
                for listing in stock_listings(reading.offers or []) if reading else []:
                    wanted.setdefault((listing["listing_id"], t.location_code, t.language_code), {**listing, "keyword": t.keyword, "paid": True})
                for listing in store_listings(reading.offers or [], stores) if reading else []:  # free: answered from the store's page or skipped
                    wanted.setdefault((listing["listing_id"], t.location_code, t.language_code), {**listing, "keyword": t.keyword, "paid": False})
    posted, failed, from_stores = 0, 0, 0
    async with fresh_worker_session() as db:
        for (listing_id, location, language), listing in wanted.items():
            recent = await db.scalar(select(CompetitorStockCheck.id).where(
                CompetitorStockCheck.listing_id == listing_id, CompetitorStockCheck.location_code == location,
                CompetitorStockCheck.status != "failed", CompetitorStockCheck.posted_at >= now - timedelta(days=REFRESH_DAYS)).limit(1))
            if recent is not None:
                continue
            if row := await _from_store(db, listing, stores, listing_id, location, language, now):  # no paid lookup for an approved store
                db.add(row)
                from_stores += 1
                continue
            if not listing["paid"]:  # a store listing with no matching product on the store's page: never a paid lookup
                continue
            if posted_today + posted >= settings.stock_checks_per_day:
                await db.commit()
                return {"wanted": len(wanted), "posted": posted, "failed": failed, "from_stores": from_stores,
                        "stopped": f"the daily cap of {settings.stock_checks_per_day} lookups"}
            try:
                api = api or MerchantAPI()
                task = await api.product_info(listing_id, location, language)
            except Exception as exc:  # noqa: BLE001 — not configured or refused; tried again next hour
                logger.warning("stock check for %s: %s", listing_id, exc)
                failed += 1
                continue
            db.add(CompetitorStockCheck(listing_id=listing_id, location_code=location, language_code=language, keyword=listing["keyword"],
                                        title=listing.get("title"), status="pending", task_id=task.task_id, cost_usd=task.cost_usd))
            posted += 1
        await db.commit()
    return {"wanted": len(wanted), "posted": posted, "failed": failed, "from_stores": from_stores}


async def _from_store(db, listing: dict, stores: dict, listing_id: str, location: int, language: str, now: datetime) -> CompetitorStockCheck | None:
    """A finished stock lookup read from the competitor store's own page (Firecrawl phase 2) when the listing's seller is an approved store
    and the store collector has read a product matching the listing's title: no DataForSEO call. None otherwise."""
    domain = seller_store(listing.get("seller"), stores)
    title = listing_title(listing.get("title"), listing.get("seller"), domain) if domain else ""
    matches = await store_matches(db, title, domains=[domain], limit=1, today=now.date()) if domain else []
    if not matches:
        return None
    m = matches[0]
    return CompetitorStockCheck(
        listing_id=listing_id, location_code=location, language_code=language, keyword=listing["keyword"], title=listing.get("title"),
        status="done", source="firecrawl", url=m["url"], cost_usd=0, captured_at=datetime.combine(m["captured_on"], time(), tzinfo=timezone.utc),
        sellers=[{"name": listing.get("seller"), "availability": m["availability"], "price": float(m["price"]) if m["price"] is not None else None,
                  "currency": m["currency"] or listing.get("currency")}],
    )


@celery_app.task(name="app.tasks.stock_checks.poll_stock_checks_task")
def poll_stock_checks_task() -> dict:
    return asyncio.run(poll_stock_checks())


@track_job("poll_stock_checks")
async def poll_stock_checks(api: MerchantAPI | None = None) -> dict:
    done, failed = 0, 0
    async with fresh_worker_session() as db:
        rows = (await db.execute(select(CompetitorStockCheck).where(CompetitorStockCheck.status == "pending"))).scalars().all()
        if not rows:
            return {"done": 0, "failed": 0}
        try:
            api = api or MerchantAPI()
        except Exception as exc:  # noqa: BLE001 — not configured; nothing can move
            return {"skipped": str(exc)}
        for row in rows:
            try:
                result = await api.get_task("product_info", row.task_id)
            except Exception as exc:  # noqa: BLE001 — polled again next time
                logger.warning("stock check %s: %s", row.id, exc)
                continue
            if result.state == "pending":
                continue
            info = parse_product_info(result.result or {}) if result.state == "done" else None
            if info is None:
                row.status, row.error = "failed", result.message or "no product page in the answer"
                failed += 1
            else:
                row.status, row.captured_at = "done", datetime.now(timezone.utc)
                row.sellers = [{k: s.get(k) for k in ("name", "availability", "price", "currency")} for s in info["sellers"]]
                row.title = row.title or info.get("title")
                done += 1
        await db.commit()
    return {"done": done, "failed": failed}
