"""Product enrichment workflow on top of the DataForSEO Merchant API
(app/connectors/dataforseo_merchant.py): find a product's Google Shopping
listing, let the client confirm it, then pull its pictures, specifications
and market prices onto the product.

Why the confirmation step: a name search ("Recovery Slide") can return a
competitor's similar product. Attaching those specs to the client's SKU
would present someone else's data as theirs, so nothing is written to the
product until a person picks the right listing.

What lands on the product when details arrive:
- image_url: the listing's first image, only if the product had none
  (a client's own photo is never replaced);
- attributes["market"]: specifications, features, price range across
  sellers, seller count, listing id and fetch time. Merged into the
  existing attributes, so extracted use_case/material/etc. are untouched.

Tasks are polled by poll_product_enrichments_task (every minute, app/worker.py).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.config import settings
from app.connectors.dataforseo_merchant import MerchantAPI, parse_candidates, parse_product_info
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.org_status import active_organization_ids
from app.models import Organization, Product, ProductEnrichment
from app.worker import celery_app

logger = logging.getLogger(__name__)

ACTIVE = ("searching", "fetching_details")
# A priority-2 task finishes in about a minute and priority 1 within ~45;
# anything still pending after this is treated as lost.
PENDING_TIMEOUT = timedelta(hours=2)


class EnrichmentLimitError(RuntimeError):
    pass


async def enrichments_today(db, organization_id) -> int:
    since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return await db.scalar(
        select(func.count()).select_from(ProductEnrichment).where(
            ProductEnrichment.organization_id == organization_id, ProductEnrichment.created_at >= since
        )
    ) or 0


async def start_enrichment(db, product: Product, keyword: str | None, user_id=None, api: MerchantAPI | None = None) -> ProductEnrichment:
    """Posts the Google Shopping search. Caller commits."""
    if await enrichments_today(db, product.organization_id) >= settings.dataforseo_merchant_enrichments_per_org_per_day:
        raise EnrichmentLimitError(
            f"Daily limit of {settings.dataforseo_merchant_enrichments_per_org_per_day} product lookups reached; try tomorrow."
        )
    api = api or MerchantAPI()
    search = (keyword or product.name).strip()
    posted = await api.search_products(search)
    enrichment = ProductEnrichment(
        organization_id=product.organization_id,
        product_id=product.id,
        status="searching",
        search_keyword=search,
        search_task_id=posted.task_id,
        cost_usd=posted.cost_usd,
        requested_by=user_id,
    )
    db.add(enrichment)
    return enrichment


async def select_listing(db, enrichment: ProductEnrichment, listing_id: str, api: MerchantAPI | None = None) -> None:
    """The client confirmed which listing is theirs: fetch its details. Caller commits."""
    if enrichment.status != "candidates_ready":
        raise ValueError(f"Can't choose a listing while the lookup is '{enrichment.status}'.")
    if listing_id not in {c["listing_id"] for c in enrichment.candidates or []}:
        raise ValueError("That listing isn't one of the suggested matches.")
    api = api or MerchantAPI()
    posted = await api.product_info(listing_id)
    enrichment.selected_listing_id = listing_id
    enrichment.info_task_id = posted.task_id
    enrichment.cost_usd = float(enrichment.cost_usd or 0) + posted.cost_usd
    enrichment.status = "fetching_details"


def apply_details(product: Product, details: dict) -> None:
    if not product.image_url and details.get("images"):
        product.image_url = details["images"][0]
    market = {
        "source": "google_shopping",
        "listing_id": details.get("listing_id"),
        "title": details.get("title"),
        "specifications": details.get("specifications") or [],
        "features": details.get("features") or [],
        "price_min": details.get("price_min"),
        "price_max": details.get("price_max"),
        "currency": details.get("currency"),
        "sellers_count": len(details.get("sellers") or []),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }
    product.attributes = {**(product.attributes or {}), "market": market}


async def advance(db, enrichment: ProductEnrichment, api: MerchantAPI) -> str:
    """Poll the row's outstanding task once and move it forward. Caller commits."""
    age = datetime.now(timezone.utc) - (enrichment.updated_at or enrichment.created_at)
    kind, task_id = (
        ("products", enrichment.search_task_id) if enrichment.status == "searching" else ("product_info", enrichment.info_task_id)
    )
    task = await api.get_task(kind, task_id)
    if task.state == "pending":
        if age > PENDING_TIMEOUT:
            enrichment.status, enrichment.error = "failed", "DataForSEO didn't return results in time."
        return enrichment.status
    if task.state == "error":
        enrichment.status, enrichment.error = "failed", task.message
        return enrichment.status

    if enrichment.status == "searching":
        enrichment.candidates = parse_candidates(task.result)
        if enrichment.candidates:
            enrichment.status = "candidates_ready"
        else:
            enrichment.status, enrichment.error = "failed", f"No Google Shopping listings found for '{enrichment.search_keyword}'."
    else:
        details = parse_product_info(task.result)
        if details is None:
            enrichment.status, enrichment.error = "failed", "The listing's details were empty."
        else:
            enrichment.details = details
            product = await db.get(Product, enrichment.product_id)
            if product is not None:
                apply_details(product, details)
            enrichment.status = "done"
    return enrichment.status


@celery_app.task(name="app.tasks.product_enrichment.poll_product_enrichments_task")
def poll_product_enrichments_task() -> dict:
    return asyncio.run(_poll_all())


@track_job("poll_product_enrichments")
async def _poll_all(api: MerchantAPI | None = None) -> dict:
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    advanced, failed = 0, 0
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            rows = (
                (await db.execute(select(ProductEnrichment).where(ProductEnrichment.status.in_(ACTIVE)))).scalars().all()
            )
            if not rows:
                continue
            try:
                api = api or MerchantAPI()
            except Exception as exc:  # noqa: BLE001 — not configured; nothing can move
                logger.warning("product enrichment: %s", exc)
                return {"skipped": str(exc)}
            for row in rows:
                try:
                    before = row.status
                    if await advance(db, row, api) != before:
                        advanced += 1
                except Exception as exc:  # noqa: BLE001 — one row's failure isolated
                    row.status, row.error = "failed", str(exc)[:500]
                    failed += 1
            await db.commit()
    return {"advanced": advanced, "failed": failed}

