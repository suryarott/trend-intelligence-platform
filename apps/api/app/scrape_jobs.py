"""On-demand scrape jobs (migration 0110): a client's new product is read on its market's marketplaces now by the product scraper
(its POST /api/jobs, product-scraper backend/jobs_api.py) instead of at the next daily run, so the product page shows prices,
ranks and competing listings within seconds.

This module records the job (queued) and answers the product page (live_data). Sending and loading the results are separate.
Only the phrase and the market leave the platform, never the organisation or the product (the rule in app/tasks/client_keywords.py).

No job when: the scraper's job API is not configured (configured()), the phrase was read in the last FRESH_FOR (the daily run or another client: the stored rows show at once), a job for
it is already running for this client, or the client has started settings.scrape_jobs_per_org_per_day today. A catalog upload
starts jobs for its first CATALOG_LIVE_PRODUCTS products only; the daily run reads the rest the next morning.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.config import settings
from app.market_trend import search_keyword
from app.models import MarketplaceListingSnapshot, Product, ScrapeJob

ACTIVE = ("queued", "sent")
FRESH_FOR = timedelta(hours=12)
CATALOG_LIVE_PRODUCTS = 20
MARKETS = ("US", "IN")
MAX_LISTINGS = 60


def configured() -> bool:
    """Whether jobs can reach the scraper: without its address and secret none is queued."""
    return bool(settings.scraper_jobs_url and settings.scraper_jobs_secret)


def market() -> str:
    """This server's market as the scraper and the snapshots know it. Fails on a misconfigured MARKET."""
    code = settings.market.upper()
    if code not in MARKETS:
        raise ValueError(f"MARKET must be one of {MARKETS}, not {settings.market!r}")
    return code


def phrase_for(product: Product) -> str | None:
    """The phrase the scraper searches: the one every collector uses, cut to the column."""
    phrase = search_keyword(product)
    return phrase[:200] if phrase else None


async def recently_read(db, phrase: str, code: str) -> bool:
    """Whether any marketplace's results for the phrase landed in the last FRESH_FOR."""
    since = datetime.now(timezone.utc) - FRESH_FOR
    return bool(await db.scalar(select(
        select(MarketplaceListingSnapshot.id).where(
            MarketplaceListingSnapshot.query == phrase, MarketplaceListingSnapshot.country == code,
            MarketplaceListingSnapshot.captured_at >= since,
        ).exists()
    )))


async def running_job(db, phrase: str, code: str) -> ScrapeJob | None:
    """This client's queued or sent job for the phrase (row-level security limits it to the client)."""
    since = datetime.now(timezone.utc) - FRESH_FOR
    return await db.scalar(select(ScrapeJob).where(
        ScrapeJob.phrase == phrase, ScrapeJob.market == code, ScrapeJob.status.in_(ACTIVE), ScrapeJob.created_at >= since,
    ).limit(1))


async def jobs_today(db, organization_id) -> int:
    since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return await db.scalar(select(func.count()).select_from(ScrapeJob).where(
        ScrapeJob.organization_id == organization_id, ScrapeJob.created_at >= since,
    )) or 0


async def queue_live_read(db, product: Product) -> ScrapeJob | None:
    """A queued job for the product's phrase, or None when none is needed or allowed (module docstring). Caller commits."""
    if not configured():
        return None
    phrase, code = phrase_for(product), market()
    if not phrase or await recently_read(db, phrase, code) or await running_job(db, phrase, code):
        return None
    if await jobs_today(db, product.organization_id) >= settings.scrape_jobs_per_org_per_day:
        return None
    job = ScrapeJob(organization_id=product.organization_id, product_id=product.id, market=code, phrase=phrase, status="queued")
    db.add(job)
    await db.flush()  # the next product's checks see this job
    return job


async def queue_catalog_reads(db, products: list[Product]) -> int:
    """Jobs for a catalog upload's first CATALOG_LIVE_PRODUCTS products. Returns how many were queued. Caller commits."""
    return sum([await queue_live_read(db, p) is not None for p in products[:CATALOG_LIVE_PRODUCTS]])


async def live_data(db, product: Product) -> dict:
    """The product page's live marketplace state: collecting (a job is running), ready (results are stored), failed (the last job
    failed and nothing is stored) or none; with the latest day's results for the phrase, every marketplace, in rank order."""
    phrase, code = phrase_for(product), market()
    job = await db.scalar(
        select(ScrapeJob).where(ScrapeJob.product_id == product.id).order_by(ScrapeJob.created_at.desc()).limit(1)
    ) if phrase else None
    day = await db.scalar(select(func.max(MarketplaceListingSnapshot.captured_on)).where(
        MarketplaceListingSnapshot.query == phrase, MarketplaceListingSnapshot.country == code,
        MarketplaceListingSnapshot.page_type == "search",
    )) if phrase else None
    listings = (await db.execute(
        select(MarketplaceListingSnapshot).where(
            MarketplaceListingSnapshot.query == phrase, MarketplaceListingSnapshot.country == code,
            MarketplaceListingSnapshot.page_type == "search", MarketplaceListingSnapshot.captured_on == day,
        ).order_by(MarketplaceListingSnapshot.marketplace, MarketplaceListingSnapshot.rank).limit(MAX_LISTINGS)
    )).scalars().all() if day else []
    return {"phrase": phrase, "market": code, "status": status_of(job, bool(listings)), "captured_on": day,
            "job": job, "listings": listings}


def status_of(job: ScrapeJob | None, has_listings: bool) -> str:
    if job is not None and job.status in ACTIVE:
        return "collecting"
    if has_listings:
        return "ready"
    return "failed" if job is not None and job.status == "failed" else "none"
