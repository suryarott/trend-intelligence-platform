"""Celery task: publish_client_seed_keywords — tell the collectors what the
clients sell.

The collectors (apps/ingestion-engine) search fixed query sets and are not
allowed to read client data. This task reads every client's products (their own
active ones first, then their industry's market ideas, app/market_watchlist.py),
the categories they chose to explore before their industry ideas (app/market_discovery.py),
takes each one's generic search phrase (app/market_trend.py::search_keyword: the
AI-extracted phrase, else the product's name) and writes the de-duplicated list,
own products first, into collector_seed_keywords (migration 0051). Only the
phrases are stored, never an organisation id or SKU.

Hourly and cheap, so a product added now is searched by the next collector run.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.market_discovery import DISCOVERY_SOURCE
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.org_status import active_organization_ids
from app.models import CollectorGooglePhrase, CollectorIndustry, CollectorRankPhrase, CollectorSeedKeyword, Organization, Product, TrackedKeyword
from app.worker import celery_app

MAX_KEYWORD_LENGTH = 100  # longer than any real search phrase: a description pasted into a name


@celery_app.task(name="app.tasks.client_keywords.publish_client_seed_keywords_task")
def publish_client_seed_keywords_task() -> dict:
    return asyncio.run(publish_client_seed_keywords())


@track_job("publish_client_seed_keywords")
async def publish_client_seed_keywords() -> dict:
    async with fresh_worker_session() as db:
        org_ids = list((await db.execute(active_organization_ids())).scalars().all())

    own_lists: list[list[str]] = []  # per client: their own products' phrases
    idea_lists: list[list[str]] = []  # per client: their market ideas' phrases
    industries: set[str] = set()  # every industry an active client chose (migration 0069)
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            org = await db.get(Organization, org_id)
            industries.update((org.industries or []) if org else [])
            products = (
                await db.execute(
                    select(Product)
                    .where(Product.status.in_(("active", WATCH_STATUS)))
                    .order_by(Product.status != "active", Product.source != DISCOVERY_SOURCE, Product.created_at)  # own, chosen, industry
                    .limit(settings.client_seed_keywords_per_org)
                )
            ).scalars().all()
        own, ideas = [], []
        for product in products:
            keyword = search_keyword(product)
            if keyword and len(keyword) <= MAX_KEYWORD_LENGTH:
                (own if product.status == "active" else ideas).append(keyword)
        own_lists.append(own)
        idea_lists.append(ideas)

    # Own products before market ideas, and round-robin across clients inside each
    # group, so a client with 200 products cannot crowd the pool for the others.
    ordered = _round_robin(own_lists) + _round_robin(idea_lists)
    keywords = list(dict.fromkeys(ordered))[: settings.client_seed_keywords_total]
    own_published = set(_round_robin(own_lists))
    async with fresh_worker_session() as db:
        await db.execute(delete(CollectorSeedKeyword).where(CollectorSeedKeyword.keyword.not_in(keywords)))
        for position, keyword in enumerate(keywords):
            stmt = pg_insert(CollectorSeedKeyword).values(keyword=keyword, rank=position)
            await db.execute(stmt.on_conflict_do_update(index_elements=["keyword"], set_={"rank": position}))
        await db.execute(delete(CollectorIndustry).where(CollectorIndustry.industry.not_in(industries)))
        for industry in industries:
            await db.execute(pg_insert(CollectorIndustry).values(industry=industry).on_conflict_do_nothing())
        await db.commit()
    rank_published = await publish_rank_phrases(org_ids, set(keywords))
    google_published = await publish_google_phrases(org_ids)
    return {"organizations": len(org_ids), "keywords_published": len(keywords), "own_products": sum(1 for k in keywords if k in own_published),
            "industries_published": len(industries), "rank_phrases_published": rank_published, "google_phrases_published": google_published}


async def publish_google_phrases(org_ids) -> int:
    """The phrases of the clients that set their website (Organization.website_domain): their own active products' phrases, then the
    phrases they track, round-robin across clients, into collector_google_phrases for the Google rank collector (docs/SEO_RANK_PLAN.md,
    part B). Phrase only: no organisation and no website leaves this task. Read only while the `google_rank_tracker` switch is on."""
    lists: list[list[str]] = []
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            org = await db.get(Organization, org_id)
            if org is None or not org.website_domain:
                continue
            products = (await db.execute(select(Product).where(Product.status == "active").order_by(Product.created_at)
                                         .limit(settings.client_seed_keywords_per_org))).scalars().all()
            tracked = (await db.execute(select(TrackedKeyword.phrase).order_by(TrackedKeyword.created_at))).scalars().all()
        own = [k for p in products if (k := search_keyword(p)) and len(k) <= MAX_KEYWORD_LENGTH]
        lists.append(list(dict.fromkeys(own + list(tracked))))
    phrases = list(dict.fromkeys(_round_robin(lists)))[: settings.google_rank_phrases_total]
    async with fresh_worker_session() as db:
        await db.execute(delete(CollectorGooglePhrase).where(CollectorGooglePhrase.phrase.not_in(phrases)))
        for position, phrase in enumerate(phrases):
            stmt = pg_insert(CollectorGooglePhrase).values(phrase=phrase, rank=position)
            await db.execute(stmt.on_conflict_do_update(index_elements=["phrase"], set_={"rank": position}))
        await db.commit()
    return len(phrases)


async def publish_rank_phrases(org_ids, seeds: set[str]) -> int:
    """The phrases clients track in the rank tracker that the collectors do not already search (rank tracker phase 3), oldest tracking
    first and round-robin across clients, into collector_rank_phrases. Only the Amazon snapshot collector reads that list, and only while
    the `rank_tracker_new_phrases` switch is on, so nothing else is searched (or paid for) because a client tracks a phrase."""
    lists: list[list[str]] = []
    for org_id in org_ids:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            rows = (await db.execute(select(TrackedKeyword.phrase).order_by(TrackedKeyword.created_at))).scalars().all()
        lists.append([p for p in dict.fromkeys(rows) if p not in seeds])
    phrases = list(dict.fromkeys(_round_robin(lists)))[: settings.rank_new_phrases_total]
    async with fresh_worker_session() as db:
        await db.execute(delete(CollectorRankPhrase).where(CollectorRankPhrase.phrase.not_in(phrases)))
        for position, phrase in enumerate(phrases):
            stmt = pg_insert(CollectorRankPhrase).values(phrase=phrase, rank=position)
            await db.execute(stmt.on_conflict_do_update(index_elements=["phrase"], set_={"rank": position}))
        await db.commit()
    return len(phrases)


def _round_robin(lists: list[list[str]]) -> list[str]:
    """First of each list, then second of each, ... : every client gets a share."""
    return [lst[i] for i in range(max((len(lst) for lst in lists), default=0)) for lst in lists if i < len(lst)]
