"""Celery tasks for the upside list (app/upside.py):

record_upside_picks  keep what each client's list showed this week (one row per product per week; re-running the same week adds nothing)
check_upside_picks   28+ days later, compare each pick with Amazon then: its monthly sales and best chart place from the newest snapshots of
                     the last 7 days, and an outcome (upside.outcome). Picks are checked once; with no fresh snapshot the outcome is no_data.
                     A pick from another marketplace ("<marketplace>:<id>", app/marketplace_candidates.py) is checked against its best place
                     on that marketplace's newest list pages; with no fresh read of them its outcome is no_data."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app import marketplace_candidates
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.models import AmazonBestsellerSnapshot, AmazonListingSnapshot, Organization, UpsidePick
from app.org_status import active_organization_ids
from app.upside import CHECK_DAYS, build_upside, outcome
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.upside_picks.record_upside_picks_task")
def record_upside_picks_task() -> dict:
    return asyncio.run(record_upside_picks())


@track_job("record_upside_picks")
async def record_upside_picks() -> dict:
    today = datetime.now(timezone.utc).date()
    week = today - timedelta(days=today.weekday())
    async with fresh_worker_session() as db:
        org_ids = list((await db.execute(active_organization_ids())).scalars().all())
    recorded, failed = 0, 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                org = await db.get(Organization, org_id)
                for position, item in enumerate((await build_upside(db, org, today)).items, start=1):
                    parts = {"sales_speed": item.sales_speed, "virality": item.virality, "returns": item.returns,
                             "monthly_upside": item.monthly_upside, "social_growth_pct": item.social_growth_pct, "chart_rank": item.chart_rank,
                             "creator_mentions": item.creator_mentions, "stage": item.stage}
                    result = await db.execute(pg_insert(UpsidePick).values(
                        organization_id=org_id, week=week, asin=item.asin, title=item.title, position=position, score=item.score, parts=parts,
                        price=item.price, bought_past_month=item.bought_past_month, chart_rank=item.chart_rank,
                    ).on_conflict_do_nothing(index_elements=["organization_id", "week", "asin"]))
                    recorded += result.rowcount or 0
                await db.commit()
        except Exception:  # noqa: BLE001 — one client's failure does not stop the others
            logger.exception("upside picks failed for %s", org_id)
            failed += 1
    return {"organizations": len(org_ids), "recorded": recorded, "failed": failed, "week": week.isoformat()}


@celery_app.task(name="app.tasks.upside_picks.check_upside_picks_task")
def check_upside_picks_task() -> dict:
    return asyncio.run(check_upside_picks())


FRESH_DAYS = 7  # a snapshot older than this does not say what happens now


@track_job("check_upside_picks")
async def check_upside_picks() -> dict:
    today = datetime.now(timezone.utc).date()
    since = today - timedelta(days=FRESH_DAYS)
    async with fresh_worker_session() as db:
        org_ids = list((await db.execute(active_organization_ids())).scalars().all())
        places, fresh_marketplaces = await marketplace_candidates.fresh_list_places(db, settings.market, since)
    results: dict[str, int] = {}
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            due = (await db.execute(select(UpsidePick).where(UpsidePick.checked_on.is_(None), UpsidePick.week <= today - timedelta(days=CHECK_DAYS)))).scalars().all()
            if not due:
                continue
            asins = sorted({p.asin for p in due if ":" not in p.asin})  # Amazon picks; the others are read from `places`
            bought: dict[str, int | None] = {}
            for asin, captured_on, value in (await db.execute(
                select(AmazonListingSnapshot.asin, AmazonListingSnapshot.captured_on, AmazonListingSnapshot.bought_past_month)
                .where(AmazonListingSnapshot.asin.in_(asins), AmazonListingSnapshot.captured_on >= since)
                .order_by(AmazonListingSnapshot.captured_on.desc())
            )).all():
                bought.setdefault(asin, value)  # newest first
            newest_chart = {k: d for k, d in (await db.execute(
                select(AmazonBestsellerSnapshot.list_key, func.max(AmazonBestsellerSnapshot.captured_on))
                .where(AmazonBestsellerSnapshot.captured_on >= since).group_by(AmazonBestsellerSnapshot.list_key)
            )).all()}
            ranks: dict[str, int] = {}
            for asin, list_key, captured_on, rank in (await db.execute(
                select(AmazonBestsellerSnapshot.asin, AmazonBestsellerSnapshot.list_key, AmazonBestsellerSnapshot.captured_on, AmazonBestsellerSnapshot.rank)
                .where(AmazonBestsellerSnapshot.asin.in_(asins), AmazonBestsellerSnapshot.captured_on >= since)
            )).all():
                if newest_chart.get(list_key) == captured_on:
                    ranks[asin] = min(ranks.get(asin, rank), rank)
            for pick in due:
                marketplace = pick.asin.split(":", 1)[0] if ":" in pick.asin else None
                if marketplace:
                    pick.bought_after, pick.chart_rank_after = None, places.get(pick.asin)
                    rank_before = pick.chart_rank if marketplace in fresh_marketplaces else None
                else:
                    pick.bought_after, pick.chart_rank_after = bought.get(pick.asin), ranks.get(pick.asin)
                    # without any fresh chart snapshot "not on the chart" cannot be told apart from "not read": no_data, not gone
                    rank_before = pick.chart_rank if newest_chart else None
                pick.outcome = outcome(pick.bought_past_month, pick.bought_after, rank_before, pick.chart_rank_after)
                pick.checked_on = today
                results[pick.outcome] = results.get(pick.outcome, 0) + 1
            await db.commit()
    return {"organizations": len(org_ids), "checked": sum(results.values()), **results}
