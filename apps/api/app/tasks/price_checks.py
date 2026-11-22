"""Competitor price checks: read the market for each tracked product on a schedule.

One Google Shopping search per phrase and market (app/connectors/dataforseo_merchant.py,
$0.002, ~50 priced offers with seller names) lands in the shared table merchant_search_prices.
That table holds public market prices, not client data, so every client tracking "cricket bat"
in the US reads the same row and only one paid call is made. What each client tracks is private
(product_price_tracking, RLS); the comparison with their own price is computed when read
(app/price_position.py).

  ensure_reading   the reading to show for a phrase + market: the current one if there is one
                   (fresh, still pending, or failed too recently to retry), else post a search.
  plan_price_checks_task   hourly: for every tracked product of every active organization, ensure_reading.
                           Cheap when nothing is due, which is almost always.
  poll_price_checks_task   every minute: collect finished searches (a priority-2 task takes ~1 minute).

Spend is bounded three ways: the kill switch (competitor_pricing_enabled), a hard daily cap on
searches across all clients (price_checks_per_day) and a cap on tracked products per client
(the plan's price_tracked limit, app/plans.py, enforced when tracking starts).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.config import settings
from app.connectors.dataforseo_merchant import MerchantAPI, TaskResult, parse_search_offers
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.models import MerchantSearchPrice, ProductPriceTracking
from app.org_status import active_organization_ids
from app.price_position import usable_offers
from app.pricing_markets import enabled_markets, MARKETS
from app.worker import celery_app

logger = logging.getLogger(__name__)

# A priority-2 search finishes in ~1 minute; anything pending after this is treated as lost.
PENDING_TIMEOUT = timedelta(hours=2)
# A failed search is not retried straight away (it would just cost again).
RETRY_FAILED_AFTER = timedelta(hours=6)


class PriceCheckLimitError(RuntimeError):
    """A paid search was not posted: the kill switch is off or today's cap is reached."""


async def searches_today(db) -> int:
    since = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return await db.scalar(
        select(func.count()).select_from(MerchantSearchPrice).where(MerchantSearchPrice.created_at >= since)
    ) or 0


async def ensure_reading(
    db, keyword: str, location_code: int, language_code: str, fresh_days: int = 7, api: MerchantAPI | None = None
) -> tuple[MerchantSearchPrice, bool]:
    """(the reading row for this phrase and market, whether a paid search was just posted).
    Caller commits."""
    # One clients' request and the hourly planner must not both pay for the same phrase.
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"price|{keyword}|{location_code}|{language_code}"))))
    now = datetime.now(timezone.utc)
    latest = await db.scalar(
        select(MerchantSearchPrice)
        .where(
            MerchantSearchPrice.keyword == keyword,
            MerchantSearchPrice.location_code == location_code,
            MerchantSearchPrice.language_code == language_code,
        )
        .order_by(MerchantSearchPrice.created_at.desc())
        .limit(1)
    )
    if latest is not None:
        current = (
            latest.status == "pending"
            or (latest.status == "done" and latest.captured_at is not None and latest.captured_at > now - timedelta(days=fresh_days))
            or (latest.status == "failed" and latest.created_at > now - RETRY_FAILED_AFTER)
        )
        if current:
            return latest, False

    if not settings.competitor_pricing_enabled:
        raise PriceCheckLimitError("Competitor pricing is switched off.")
    if await searches_today(db) >= settings.price_checks_per_day:
        raise PriceCheckLimitError(f"Daily limit of {settings.price_checks_per_day} price searches reached.")
    api = api or MerchantAPI()
    posted = await api.search_offers(keyword, location_code, language_code)
    row = MerchantSearchPrice(
        keyword=keyword, location_code=location_code, language_code=language_code,
        status="pending", task_id=posted.task_id, cost_usd=posted.cost_usd,
    )
    db.add(row)
    await db.flush()
    return row, True


def advance_reading(row: MerchantSearchPrice, task: TaskResult) -> str:
    """Move one pending reading forward from its task's state. Caller commits."""
    if task.state == "pending":
        if datetime.now(timezone.utc) - row.created_at > PENDING_TIMEOUT:
            row.status, row.error = "failed", "DataForSEO didn't return results in time."
        return row.status
    if task.state == "error":
        row.status, row.error = "failed", task.message
        return row.status
    offers = parse_search_offers(task.result or {})
    row.offers = offers
    row.offers_count = len(offers)
    row.currency = usable_offers(offers)[2]
    row.status, row.captured_at = "done", datetime.now(timezone.utc)  # zero offers is a real answer ("not enough to compare")
    return row.status


@celery_app.task(name="app.tasks.price_checks.poll_price_checks_task")
def poll_price_checks_task() -> dict:
    return asyncio.run(_poll())


@track_job("poll_price_checks")
async def _poll(api: MerchantAPI | None = None) -> dict:
    advanced, failed = 0, 0
    async with fresh_worker_session() as db:
        rows = (await db.execute(select(MerchantSearchPrice).where(MerchantSearchPrice.status == "pending"))).scalars().all()
        if not rows:
            return {"advanced": 0, "failed": 0}
        try:
            api = api or MerchantAPI()
        except Exception as exc:  # noqa: BLE001 — not configured; nothing can move
            logger.warning("price checks: %s", exc)
            return {"skipped": str(exc)}
        for row in rows:
            try:
                if advance_reading(row, await api.get_task("products", row.task_id)) != "pending":
                    advanced += 1
            except Exception as exc:  # noqa: BLE001 — one row's failure isolated; polled again next minute
                logger.warning("price check %s: %s", row.id, exc)
                failed += 1
        await db.commit()
    return {"advanced": advanced, "failed": failed}


@celery_app.task(name="app.tasks.price_checks.plan_price_checks_task")
def plan_price_checks_task() -> dict:
    return asyncio.run(_plan())


@track_job("plan_price_checks")
async def _plan(api: MerchantAPI | None = None) -> dict:
    if not settings.competitor_pricing_enabled:
        return {"skipped": "competitor pricing is switched off"}
    live_locations = {MARKETS[c].location_code for c in enabled_markets()}
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    posted, reused, failed = 0, 0, 0
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            tracked = (
                await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))
            ).scalars().all()
            for tracking in tracked:
                if tracking.location_code not in live_locations:
                    continue  # that market has been switched off
                try:
                    _, new = await ensure_reading(
                        db, tracking.keyword, tracking.location_code, tracking.language_code, tracking.frequency_days, api
                    )
                except PriceCheckLimitError as exc:
                    await db.commit()
                    logger.warning("price checks stopped: %s", exc)
                    return {"posted": posted, "reused": reused, "failed": failed, "stopped": str(exc)}
                except Exception as exc:  # noqa: BLE001 — one product's failure isolated; retried next hour
                    logger.warning("price check for %r: %s", tracking.keyword, exc)
                    failed += 1
                    continue
                posted += new
                reused += not new
            await db.commit()
    return {"posted": posted, "reused": reused, "failed": failed}
