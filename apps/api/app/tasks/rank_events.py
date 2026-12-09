"""Celery task: evaluate_rank_events — each day, compare where every client's listings rank under the phrases it tracks with about a week
before (app/rank_tracking.py) and keep each change worth telling as a rank event: moved MIN_MOVE places or more, into or out of the top 10,
dropped out of the results, found again. The same change is kept once (UNIQUE product, phrase, capture day, kind), so a daily run over a
weekly capture never sends it twice.

Delivery follows the client's own alert rules, like demand and price events: only a rule {"metric": "rank_event", "move": n, "kinds": [...]}
sends anything (`move`: the smallest move in places worth an alert, at least MIN_MOVE; `kinds`: optional). Costs nothing and calls nothing
outside except the client's own webhook or the email service.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.models import AlertRule, RankEvent
from app.org_status import active_organization_ids
from app.rank_tracking import MIN_MOVE, event_kinds, tracker
from app.worker import celery_app

logger = logging.getLogger(__name__)

RULE_METRIC = "rank_event"
MOVES = ("moved_up", "moved_down")


def headline(product: str, ev: RankEvent) -> str:
    phrase = f"“{ev.phrase}”"
    if ev.kind in MOVES:
        return f"{product} moved {'up' if ev.kind == 'moved_up' else 'down'} {abs(ev.rank_before - ev.rank)} places under {phrase} on Amazon: #{ev.rank} (was #{ev.rank_before})"
    if ev.kind == "entered_top10":
        return f"{product} is in the top 10 under {phrase} on Amazon: #{ev.rank} (was #{ev.rank_before})"
    if ev.kind == "entered_page1":
        return f"{product} reached page 1 under {phrase} on Amazon: #{ev.rank} (was #{ev.rank_before})"
    if ev.kind == "left_top10":
        return f"{product} left the top 10 under {phrase} on Amazon: #{ev.rank} (was #{ev.rank_before})"
    if ev.kind == "dropped_out":
        return f"{product} dropped out of the top {ev.depth} under {phrase} on Amazon (was #{ev.rank_before})"
    return f"{product} is back in Amazon's results under {phrase}: #{ev.rank}"


def rule_wants(rule: dict, ev: RankEvent) -> bool:
    kinds = rule.get("kinds")
    if kinds and ev.kind not in kinds:
        return False
    if ev.kind in MOVES:
        try:
            wanted = max(MIN_MOVE, int(rule.get("move") or MIN_MOVE))
        except (TypeError, ValueError):
            wanted = MIN_MOVE
        return abs(ev.rank_before - ev.rank) >= wanted
    return True


async def _attempt_channel_delivery(db, rule, message: str) -> tuple[str, str]:
    """The alert rule's own delivery (webhook or email, app/tasks/alerts.py), imported late: app/worker.py imports both task modules."""
    from app.tasks.alerts import _attempt_channel_delivery as deliver

    return await deliver(db, rule, message)


async def record_events(db, organization_id: uuid.UUID) -> list[tuple[str, RankEvent]]:
    """(product name, new event) for every change not kept before. The session is scoped to the organization."""
    products, _, _ = await tracker(db)
    created = []
    for p in products:
        for r in p.phrases:
            for kind in event_kinds(r):
                row = {"organization_id": organization_id, "product_id": uuid.UUID(p.product_id), "phrase": r.phrase, "kind": kind,
                       "captured_on": r.captured_on, "rank": r.rank, "rank_before": r.rank_before, "before_on": r.before_on, "depth": r.depth}
                new_id = (await db.execute(pg_insert(RankEvent).values(**row).on_conflict_do_nothing(constraint="uq_rank_events_capture")
                                           .returning(RankEvent.id))).scalar_one_or_none()
                if new_id is not None:
                    created.append((p.product, await db.get(RankEvent, new_id)))
    await db.flush()
    return created


async def deliver(db, organization_id: uuid.UUID, events: list[tuple[str, RankEvent]]) -> int:
    rules = (await db.execute(select(AlertRule).where(AlertRule.organization_id == organization_id, AlertRule.active.is_(True)))).scalars().all()
    rules = [r for r in rules if (r.rule_json or {}).get("metric") == RULE_METRIC]
    delivered = 0
    for product, ev in events:
        matching = [r for r in rules if rule_wants(r.rule_json, ev)]
        if not matching:
            ev.notify_status = "skipped"  # nobody asked to be told: it is in the app
            continue
        statuses = [(await _attempt_channel_delivery(db, rule, headline(product, ev)))[0] for rule in matching]
        ev.notify_status = "sent" if "sent" in statuses else "failed"
        if ev.notify_status == "sent":
            ev.notified_at = datetime.now(timezone.utc)
            delivered += 1
    await db.flush()
    return delivered


@celery_app.task(name="app.tasks.rank_events.evaluate_rank_events_task")
def evaluate_rank_events_task() -> dict:
    return asyncio.run(evaluate_rank_events())


@track_job("evaluate_rank_events")
async def evaluate_rank_events() -> dict:
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    created = delivered = failed = 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                events = await record_events(db, uuid.UUID(str(org_id)))
                if events:
                    delivered += await deliver(db, uuid.UUID(str(org_id)), events)
                await db.commit()
            created += len(events)
        except Exception:  # noqa: BLE001 — one organization's failure isolated
            logger.exception("rank events failed for organization %s", org_id)
            failed += 1
    return {"events_created": created, "events_delivered": delivered, "organizations_failed": failed}
