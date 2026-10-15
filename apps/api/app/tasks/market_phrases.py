"""Celery task: name_chart_products — give each Best Sellers chart product of the clients' industries a short generic search phrase
(market_product_phrases, migration 0076), so its virality can be measured like a client phrase. The AI is asked once per product (the
same 2-3 word product-type phrase it writes for catalogue products, app/llm.py extract_attributes); a product off every chart for
FORGET_DAYS is dropped, so the collectors stop measuring its phrase."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.bestsellers import charts_for
from app.db import fresh_worker_session
from app.jobs import track_job
from app.llm import get_llm_client
from app.models import CollectorIndustry, MarketProductPhrase
from app.worker import celery_app

logger = logging.getLogger(__name__)
NEW_PER_RUN = 150  # AI calls a run at most
FORGET_DAYS = 30
CONCURRENCY = 6


@celery_app.task(name="app.tasks.market_phrases.name_chart_products_task")
def name_chart_products_task() -> dict:
    return asyncio.run(name_chart_products())


async def _phrase(title: str) -> str | None:
    try:
        found = (await get_llm_client().extract_attributes(title)).get("search_query") or []
    except Exception:  # noqa: BLE001 — asked again next run
        return None
    return found[0] if found else None


@track_job("name_chart_products")
async def name_chart_products() -> dict:
    today = datetime.now(timezone.utc).date()
    async with fresh_worker_session() as db:
        industries = list((await db.execute(select(CollectorIndustry.industry))).scalars().all())
        charts = await charts_for(db, industries) if industries else []
        seen: dict[str, tuple[str, date]] = {}
        for chart in charts:
            for item in chart.items:
                seen.setdefault(item.asin, (item.title, chart.captured_on))
        known = set((await db.execute(select(MarketProductPhrase.asin).where(MarketProductPhrase.asin.in_(list(seen))))).scalars().all()) if seen else set()
        for asin, (_, on) in seen.items():
            if asin in known:
                await db.execute(MarketProductPhrase.__table__.update().where(MarketProductPhrase.asin == asin).values(last_seen_on=on))
        await db.execute(delete(MarketProductPhrase).where(MarketProductPhrase.last_seen_on < today - timedelta(days=FORGET_DAYS)))
        await db.commit()

    new = [(asin, title, on) for asin, (title, on) in seen.items() if asin not in known and title][:NEW_PER_RUN]
    gate = asyncio.Semaphore(CONCURRENCY)

    async def name(item):
        async with gate:
            return item, await _phrase(item[1])

    named = await asyncio.gather(*(name(item) for item in new))
    saved = 0
    async with fresh_worker_session() as db:
        for (asin, title, on), phrase in named:
            if phrase:
                await db.execute(pg_insert(MarketProductPhrase).values(asin=asin, title=title, phrase=phrase, last_seen_on=on).on_conflict_do_nothing())
                saved += 1
        await db.commit()
    return {"chart_products": len(seen), "new": len(new), "named": saved}
