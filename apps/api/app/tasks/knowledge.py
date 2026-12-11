"""Keeps the knowledge index Ask searches (app/knowledge.py, docs/RAG_PLAN.md) in step with its sources, every 30 minutes.

Market-wide cards (trends, recent news, best-seller lists) first, then each active organisation's own products with that
organisation set as tenant (RLS). Only a card whose subject changed is embedded again (the local embedder; no model call).
"""

from __future__ import annotations

import asyncio
from collections import Counter

from app import knowledge
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.llm import get_embedding_client
from app.org_status import active_organization_ids
from app.worker import celery_app


@celery_app.task(name="app.tasks.knowledge.index_knowledge_task")
def index_knowledge_task() -> dict:
    return asyncio.run(index_knowledge())


@track_job("index_knowledge")
async def index_knowledge() -> dict:
    embedder = get_embedding_client()
    async with fresh_worker_session() as db:
        market = [*await knowledge.trend_cards(db), *await knowledge.news_cards(db),
                  *await knowledge.bestseller_cards(db, settings.market)]
        result = {"market": await knowledge.sync_cards(db, embedder, market)}
        await db.commit()
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
        products: Counter = Counter()
        for org_id in org_ids:
            await set_tenant(db, str(org_id))
            products.update(await knowledge.sync_cards(db, embedder, await knowledge.product_cards(db, org_id), org_id))
            await db.commit()
    return {**result, "products": dict(products), "organizations": len(org_ids)}
