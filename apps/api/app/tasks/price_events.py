"""Celery task: evaluate_price_events — compare each followed product's newest market reading with the one before it
(app/price_events.py) and keep what changed as events the client sees on the Pricing screen and, if they set up an alert rule
for it, receives by that rule's email or webhook.

Same shape as demand sensing (app/tasks/demand_sensing.py): events are stored whether or not anything was sent; delivery follows the
client's own alert rules, and only a rule {"metric": "price_event", "kinds": [optional], "undercut_pct": n, "market_moved_pct": n}
sends anything, so nobody gets email they did not ask for. It costs nothing and calls nothing outside except the client's own
webhook or the email service: the readings are already in the shared table, paid for by the weekly price checks.

Only a reading captured in the last NEW_READING_DAYS days can raise an event (an old one would announce a change that is weeks stale
the first time this runs), and a product gets at most one event of a kind per COOLDOWN_DAYS.

Competitor stores (Firecrawl phase 2, app/competitor_stores.py) add events from the stores' own pages for the STORE_MATCHES store products
closest to each followed product: a price drop, out of stock, back in stock, or new at the store. Their details say source "firecrawl".
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.market_watchlist import WATCH_STATUS
from app.models import AlertRule, CompetitorStockCheck, MerchantSearchPrice, Organization, PriceEvent, Product, ProductPriceTracking
from app.org_status import active_organization_ids
from app.competitor_stores import approved_stores, reading_id as store_reading_id, store_events, store_listings, store_matches
from app.deals import discount_event
from app.price_events import detect, rule_wants
from app.stock_checks import event as stock_event, newly_out, stock_listings
from app.worker import celery_app

logger = logging.getLogger(__name__)

NEW_READING_DAYS = 3
STORE_MATCHES = 3  # the closest competitor-store products per followed product whose changes are events
COOLDOWN_DAYS = 7
RULE_METRIC = "price_event"


async def _attempt_channel_delivery(db, rule, message: str) -> tuple[str, str]:
    """The alert rule's own delivery (webhook or email, app/tasks/alerts.py). Imported late: app/worker.py imports both task modules."""
    from app.tasks.alerts import _attempt_channel_delivery as deliver

    return await deliver(db, rule, message)


@celery_app.task(name="app.tasks.price_events.evaluate_price_events_task")
def evaluate_price_events_task() -> dict:
    return asyncio.run(evaluate_price_events())


@track_job("evaluate_price_events")
async def evaluate_price_events() -> dict:
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    created = delivered = failed = 0
    for org_id in org_ids:
        try:
            made, sent = await _evaluate_org(org_id)
            created, delivered = created + made, delivered + sent
        except Exception as exc:  # noqa: BLE001 — one organization's failure must not stop the others
            logger.warning("price events for %s: %s", org_id, exc)
            failed += 1
    return {"organizations": len(org_ids), "events": created, "delivered": delivered, "failed": failed}


async def _evaluate_org(organization_id: uuid.UUID) -> tuple[int, int]:
    now = datetime.now(timezone.utc)
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        org = await db.get(Organization, organization_id)
        trackings = (await db.execute(select(ProductPriceTracking).where(ProductPriceTracking.status == "active"))).scalars().all()
        if not trackings:
            return 0, 0
        products = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_([t.product_id for t in trackings])))).scalars()}
        new_events: list[PriceEvent] = []
        stores = await approved_stores(db)
        for tracking in trackings:
            product = products.get(tracking.product_id)
            if product is None or product.status == WATCH_STATUS:
                continue
            # Competitor stores (Firecrawl): the store products matching this one, from their own pages, whatever Google Shopping shows.
            found_events: list[tuple[dict, uuid.UUID]] = []
            for match in await store_matches(db, product.name, limit=STORE_MATCHES, today=now.date()):
                if match["captured_on"] >= (now - timedelta(days=NEW_READING_DAYS)).date():
                    found_events += [(e, store_reading_id(match)) for e in store_events(match, today=now.date())]
            readings = (
                await db.execute(
                    select(MerchantSearchPrice)
                    .where(
                        MerchantSearchPrice.keyword == tracking.keyword,
                        MerchantSearchPrice.location_code == tracking.location_code,
                        MerchantSearchPrice.language_code == tracking.language_code,
                        MerchantSearchPrice.status == "done",
                        MerchantSearchPrice.captured_at.is_not(None),
                    )
                    .order_by(MerchantSearchPrice.captured_at.desc())
                    .limit(2)
                )
            ).scalars().all()
            if readings and readings[0].captured_at >= now - timedelta(days=NEW_READING_DAYS):
                latest = readings[0]
                shopping = await _stockouts(db, latest, tracking, stores)
                if len(readings) == 2:
                    own_price = float(product.price) if product.price is not None else None
                    shopping += detect(readings[1].offers or [], latest.offers or [], own_price, org.currency)
                    shopping += discount_event(readings[1].offers or [], latest.offers or [])  # a competitor's new markdown or cut
                found_events += [(e, latest.id) for e in shopping]
            for found, reading in found_events:
                last = await db.scalar(
                    select(func.max(PriceEvent.created_at)).where(PriceEvent.product_id == product.id, PriceEvent.kind == found["kind"])
                )
                if last is not None and last > now - timedelta(days=COOLDOWN_DAYS):
                    continue
                inserted = (
                    await db.execute(
                        pg_insert(PriceEvent).values(
                            organization_id=organization_id, product_id=product.id, kind=found["kind"], reading_id=reading,
                            headline=found["headline"], details=found["details"],
                        ).on_conflict_do_nothing(constraint="uq_price_events_product_kind_reading").returning(PriceEvent.id)
                    )
                ).scalar_one_or_none()
                if inserted is not None:
                    new_events.append(await db.get(PriceEvent, inserted))
        delivered = await deliver_events(db, organization_id, new_events, products) if new_events else 0
        await db.commit()
        return len(new_events), delivered


async def _stockouts(db, latest: MerchantSearchPrice, tracking: ProductPriceTracking, stores: dict | None = None) -> list[dict]:
    """A competitor_out_of_stock event when a seller of one of the cheapest competitor listings of the newest reading was in stock at the
    listing's previous lookup and is out of stock at its newest (app/stock_checks.py), or of a listing an approved competitor store sells
    (looked up on its own page). One event per product and reading at most."""
    for listing in stock_listings(latest.offers or []) + store_listings(latest.offers or [], stores or {}):
        checks = (await db.execute(
            select(CompetitorStockCheck)
            .where(CompetitorStockCheck.listing_id == listing["listing_id"], CompetitorStockCheck.location_code == tracking.location_code,
                   CompetitorStockCheck.status == "done")
            .order_by(CompetitorStockCheck.captured_at.desc()).limit(2)
        )).scalars().all()
        if len(checks) == 2 and (out := newly_out(checks[1].sellers or [], checks[0].sellers or [])):
            return [stock_event(checks[0].title or listing.get("title"), out, checks[1].captured_at.date().isoformat())]
    return []


async def deliver_events(db, organization_id: uuid.UUID, events: list[PriceEvent], products: dict) -> int:
    """Sends the new events through the organization's opted-in alert rules and records what happened on each event.
    Returns how many events were delivered by at least one rule."""
    rules = (await db.execute(select(AlertRule).where(AlertRule.organization_id == organization_id, AlertRule.active.is_(True)))).scalars().all()
    rules = [r for r in rules if (r.rule_json or {}).get("metric") == RULE_METRIC]
    delivered = 0
    for event in events:
        matching = [r for r in rules if rule_wants(r.rule_json, event.kind, event.details or {})]
        if not matching:
            event.notify_status = "skipped"  # nobody asked to be told: it is in the app
            continue
        name = products[event.product_id].name if event.product_id in products else "A product"
        statuses = [(await _attempt_channel_delivery(db, rule, f"{name}: {event.headline}"))[0] for rule in matching]
        event.notify_status = "sent" if "sent" in statuses else "failed"
        if event.notify_status == "sent":
            event.notified_at = datetime.now(timezone.utc)
            delivered += 1
    await db.flush()
    return delivered
