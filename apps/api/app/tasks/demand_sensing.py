"""Demand sensing: each day, look at every client's own products for a surge (app/demand_sensing.py) and keep what is
found as events the client sees in the app (Buy List, product page) and, if they set up an alert rule for it, receives
by that rule's email or webhook.

Delivery follows the client's own alert rules (Alert Rules screen): only a rule whose condition is "a product of mine
has a demand event" sends anything, so nobody gets email they did not ask for. Events are stored whether or not anything
was sent. Costs nothing and calls nothing outside except the client's own webhook or the email service.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import fresh_worker_session, set_tenant
from app.demand_forecast import PROMO_DAYS, build_weeks, clean_series
from app.demand_sensing import (
    COOLDOWN_DAYS, FADING_STAGES, KIND_COOLDOWN_DAYS, MIN_WEEKS, TREND_MEMORY_DAYS, detect_overstock, detect_sales_surge,
    detect_search_surge, detect_stockout_risk, detect_trend_surge, within_cooldown,
)
from app.jobs import track_job
from app.market_trend import readings_for, search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import AlertRule, DemandEvent, Product, ProductInventory, PurchaseRecommendation, Trend, TrendProductMapping
from app.org_status import active_organization_ids
from app.outcome_ledger import active_window_weeks, best_recommendation
from app.product_forecasts import load_inputs, today_utc
from app.routers.forecasting import org_currency
from app.worker import celery_app

logger = logging.getLogger(__name__)

SEARCH_READING_MAX_AGE_DAYS = 21
RULE_METRIC = "demand_event"  # an alert rule {"metric": "demand_event", "kinds": [optional list]} opts in to delivery


async def _attempt_channel_delivery(db, rule, message: str) -> tuple[str, str]:
    """The alert rule's own delivery (webhook or email, app/tasks/alerts.py). Imported late: app/worker.py imports both
    task modules, so a top-level import here would be circular."""
    from app.tasks.alerts import _attempt_channel_delivery as deliver

    return await deliver(db, rule, message)


@celery_app.task(name="app.tasks.demand_sensing.sense_demand_task")
def sense_demand_task() -> dict:
    return asyncio.run(sense_demand())


@track_job("sense_demand")
async def sense_demand() -> dict:
    today = today_utc()
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    created = delivered = failed = 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                events = await sense_org(db, uuid.UUID(str(org_id)), today)
                if events:
                    delivered += await deliver_events(db, uuid.UUID(str(org_id)), events)
                await db.commit()
            created += len(events)
        except Exception:  # noqa: BLE001 — one organization's failure isolated
            logger.exception("demand sensing failed for organization %s", org_id)
            failed += 1
    return {"events_created": created, "events_delivered": delivered, "organizations_failed": failed, "on": today.isoformat()}


async def sense_org(db, organization_id: uuid.UUID, today: date) -> list[DemandEvent]:
    """Looks at this organization's products and stores the new events (tenant-scoped by the caller's session)."""
    period_start = today - timedelta(days=today.weekday())
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
    if not products:
        return []
    rows, stockouts = await load_inputs(db, [p.id for p in products])
    keywords = {p.id: search_keyword(p) for p in products}
    readings = await readings_for(db, [k for k in keywords.values() if k], SEARCH_READING_MAX_AGE_DAYS)
    recs: dict[uuid.UUID, list[PurchaseRecommendation]] = {}
    for rec in (await db.execute(select(PurchaseRecommendation))).scalars().all():
        recs.setdefault(rec.product_id, []).append(rec)
    trend_ids = {r.trend_id for rs in recs.values() for r in rs if r.trend_id}
    trend_names = {t.id: t.name for t in (await db.execute(select(Trend).where(Trend.id.in_(trend_ids)))).scalars().all()} if trend_ids else {}
    # Running out or too much stock: the product's stock, the cover window the rule plans for, a matched trend that is fading,
    # and the currency to put a value on extra stock.
    inventories = {i.product_id: i for i in (await db.execute(select(ProductInventory))).scalars().all()}
    _, window_weeks = await active_window_weeks(db)
    fading: dict[uuid.UUID, str] = {
        pid: name
        for pid, name in (await db.execute(
            select(TrendProductMapping.product_id, Trend.name).join(Trend, Trend.id == TrendProductMapping.trend_id)
            .where(Trend.lifecycle_stage.in_(FADING_STAGES), Trend.status != "merged")
        )).all()
    }
    currency = await org_currency(db, organization_id)
    last_raised = {
        (pid, kind): last
        for pid, kind, last in (await db.execute(select(DemandEvent.product_id, DemandEvent.kind, func.max(DemandEvent.period_start)).group_by(DemandEvent.product_id, DemandEvent.kind))).all()
    }
    # The uplift each product's latest recent trend_surge reported: the next one is news only if the uplift has grown since.
    last_trend_multiplier: dict[uuid.UUID, float] = {}
    for pid, details in (await db.execute(
        select(DemandEvent.product_id, DemandEvent.details)
        .where(DemandEvent.kind == "trend_surge", DemandEvent.period_start >= today - timedelta(days=TREND_MEMORY_DAYS))
        .order_by(DemandEvent.period_start)
    )).all():
        if (details or {}).get("multiplier") is not None:
            last_trend_multiplier[pid] = float(details["multiplier"])

    created: list[DemandEvent] = []
    for product in products:
        found = []
        weeks = build_weeks(rows.get(product.id, []), stockouts.get(product.id, []), today)
        if len(weeks) >= MIN_WEEKS:
            clean, _ = clean_series(weeks)
            found.append(detect_sales_surge(clean, weeks[-1].start, weeks[-1].promo_days >= PROMO_DAYS, today))
        reading = readings.get(keywords.get(product.id) or "")
        if reading is not None:
            metrics = reading.metrics or {}
            found.append(detect_search_surge(float(reading.score), reading.direction, metrics.get("momentum_4w"), metrics.get("yoy")))
        best = best_recommendation(recs.get(product.id, []))
        inv = inventories.get(product.id)
        if best is not None and inv is not None and best.weekly_rate is not None:
            rate, multiplier = float(best.weekly_rate), float(best.demand_uplift_multiplier)
            found.append(detect_stockout_risk(inv.current_stock, best.on_order, rate, multiplier, inv.lead_time_days))
            found.append(detect_overstock(
                inv.current_stock, best.on_order, rate, multiplier, inv.lead_time_days, window_weeks, best.rate_source,
                None if inv.unit_cost is None else float(inv.unit_cost), currency, fading.get(product.id),
            ))
        if best is not None:
            found.append(detect_trend_surge(
                float(best.demand_uplift_multiplier), best.trend_driven, trend_names.get(best.trend_id), last_trend_multiplier.get(product.id),
            ))
        for event in filter(None, found):
            # A trend surge has its own rule against repeats (it must have grown since the last one); the others go quiet a while.
            quiet = KIND_COOLDOWN_DAYS.get(event["kind"], COOLDOWN_DAYS)
            if event["kind"] != "trend_surge" and within_cooldown(last_raised.get((product.id, event["kind"])), period_start, quiet):
                continue
            inserted = (await db.execute(
                pg_insert(DemandEvent).values(
                    organization_id=organization_id, product_id=product.id, kind=event["kind"], period_start=period_start,
                    headline=event["headline"], details=event["details"],
                ).on_conflict_do_nothing(constraint="uq_demand_events_product_kind_week").returning(DemandEvent.id)
            )).scalar_one_or_none()
            if inserted is not None:
                created.append(await db.get(DemandEvent, inserted))
    await db.flush()
    return created


async def deliver_events(db, organization_id: uuid.UUID, events: list[DemandEvent]) -> int:
    """Sends the new events through the organization's opted-in alert rules and records what happened on each event.
    Returns how many events were delivered by at least one rule."""
    rules = (await db.execute(select(AlertRule).where(AlertRule.organization_id == organization_id, AlertRule.active.is_(True)))).scalars().all()
    rules = [r for r in rules if (r.rule_json or {}).get("metric") == RULE_METRIC]
    names = {p.id: p.name for p in (await db.execute(select(Product).where(Product.id.in_({e.product_id for e in events})))).scalars().all()}
    delivered = 0
    for event in events:
        matching = [r for r in rules if not (r.rule_json or {}).get("kinds") or event.kind in r.rule_json["kinds"]]
        if not matching:
            event.notify_status = "skipped"  # nobody asked to be told: it is in the app
            continue
        statuses = []
        for rule in matching:
            status, _ = await _attempt_channel_delivery(db, rule, f"{names.get(event.product_id, 'A product')}: {event.headline}")
            statuses.append(status)
        event.notify_status = "sent" if "sent" in statuses else "failed"
        if event.notify_status == "sent":
            event.notified_at = datetime.now(timezone.utc)
            delivered += 1
    await db.flush()
    return delivered
