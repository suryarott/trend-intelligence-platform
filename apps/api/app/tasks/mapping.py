"""Celery task: map_products_to_trends (§17 step 2), plus the product/trend
attribute extraction (§17 step 1) it depends on.

Runs per-org, not as one global pass across every product regardless of
tenant — trend_product_mapping is RLS-protected (app/models.py's module
docstring), and this is also exactly the shape §12's own job table
describes for this job ("Batched; partial failure isolated per org"): one
org's embedding/extraction failure doesn't block any other org's mapping
run.

[SIMPLIFICATION] §17's edge case "product in multiple categories: mapping
computed per category pairing, row stores the max score" doesn't apply
here — Product.category (this codebase) is a single string, not a list,
so there's only ever one category pairing per product. Documented
simplification, not a missed case.

The 0.5/0.3/0.2 match_score weights are fixed constants, not a
settings.py entry or a scoring_rules param — unlike BR-005's 0.45
threshold and §18/§19's formula weights, the source document never flags
these "[ASSUMPTION, configurable]".
"""

from __future__ import annotations

import asyncio
import uuid

import numpy as np
from sqlalchemy import delete, select

from app.category_classifier import classify_category_by_embedding
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.llm import get_embedding_client, get_llm_client
from app.market_watchlist import WATCH_STATUS
from app.org_status import active_organization_ids
from app.models import Organization, Product, Trend, TrendProductMapping
from app.query_relevance import already_sold
from app.worker import celery_app

_SEMANTIC_SIM_WEIGHT = 0.5
_ATTRIBUTE_OVERLAP_WEIGHT = 0.3
_CATEGORY_MATCH_WEIGHT = 0.2
_ADJACENT_CATEGORY_CREDIT = 0.3  # §17: category_match = 1 if exact match, else this


def _cosine(a, b) -> float:
    a = np.asarray(a, dtype=np.float32)
    b = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denom) if denom > 0 else 0.0


def _extraction_text(product: Product) -> str:
    """What attribute extraction reads: the name, plus the description when there is one (a name alone still gives a phrase)."""
    return "\n\n".join(t for t in (product.name, product.description) if t)


@celery_app.task(name="app.tasks.mapping.map_products_to_trends_task")
def map_products_to_trends_task() -> dict:
    return asyncio.run(_map_all_orgs())


@track_job("map_products_to_trends")
async def _map_all_orgs() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(active_organization_ids())).scalars().all()]
    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _map_products_for_org(org_id)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, per §12's job table
            results[org_id] = {"error": str(exc)}
            failed += 1
    return {"organizations": len(org_ids), "failed": failed, "results": results}


async def _map_products_for_org(organization_id: str) -> dict:
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)

        # The client's catalogue plus their market ideas (app/market_watchlist.py).
        products = (
            (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
        )
        trends = (
            (await db.execute(select(Trend).where(Trend.status != "merged", Trend.centroid_embedding.is_not(None))))
            .scalars()
            .all()
        )

        created, updated, removed, skipped = 0, 0, 0, 0
        seen_pairs: set[tuple[uuid.UUID, uuid.UUID]] = set()
        sold_names = [p.name for p in products if p.status != WATCH_STATUS]

        for product in products:
            if product.status == WATCH_STATUS and already_sold(product.name, sold_names):
                # The client already sells this market idea, so it is not something to add: it matches nothing, and what it matched
                # before goes. It comes back by itself the day the product leaves the catalogue.
                gone = await db.execute(delete(TrendProductMapping).where(TrendProductMapping.product_id == product.id))
                removed += gone.rowcount or 0
                continue
            await _ensure_product_attributes(db, product)
            for trend in trends:
                await _ensure_trend_attributes(db, trend)

                if product.description_embedding is None or trend.centroid_embedding is None:
                    skipped += 1
                    continue

                semantic_sim = _cosine(trend.centroid_embedding, product.description_embedding)
                attribute_overlap = _attribute_overlap(trend, product)
                category_match = _category_match(trend, product)
                match_score = (
                    _SEMANTIC_SIM_WEIGHT * semantic_sim
                    + _ATTRIBUTE_OVERLAP_WEIGHT * attribute_overlap
                    + _CATEGORY_MATCH_WEIGHT * category_match
                )

                existing = await db.scalar(
                    select(TrendProductMapping).where(
                        TrendProductMapping.trend_id == trend.id, TrendProductMapping.product_id == product.id
                    )
                )

                threshold = (
                    settings.market_idea_mapping_threshold
                    if product.status == WATCH_STATUS
                    else settings.trend_product_mapping_threshold
                )
                if match_score >= threshold and semantic_sim >= settings.trend_product_min_semantic:
                    seen_pairs.add((trend.id, product.id))
                    if existing is not None:
                        existing.match_score = match_score
                        existing.semantic_sim = semantic_sim
                        existing.attribute_overlap = attribute_overlap
                        existing.category_match = category_match
                        updated += 1
                    else:
                        db.add(
                            TrendProductMapping(
                                trend_id=trend.id,
                                product_id=product.id,
                                organization_id=uuid.UUID(organization_id),
                                match_score=match_score,
                                semantic_sim=semantic_sim,
                                attribute_overlap=attribute_overlap,
                                category_match=category_match,
                            )
                        )
                        created += 1
                elif existing is not None:
                    # No longer clears BR-005's bar or the meaning floor
                    # (attributes/embeddings changed since the last run) — genuinely absent, not
                    # stored-and-hidden (see app/models.py's module docstring).
                    await db.delete(existing)
                    removed += 1

        await db.commit()
        return {"created": created, "updated": updated, "removed": removed, "skipped_no_embedding": skipped}


async def _ensure_product_attributes(db, product: Product) -> None:
    """Lazy, best-effort, cached on the row — never re-extracted once set,
    and a failure here just leaves attribute_overlap/semantic_sim at 0 for
    this product rather than blocking every trend's mapping against it.
    """
    if product.description_embedding is None and product.description:
        try:
            product.description_embedding = await get_embedding_client().embed_document(product.description)
        except Exception:  # noqa: BLE001
            pass
    if product.attributes is None:
        try:
            attrs = await get_llm_client().extract_attributes(_extraction_text(product))
            product.attributes = attrs
        except Exception:  # noqa: BLE001
            pass

    # The short Google-style phrase used for the market-trend reading
    # (app/market_trend.py). Products extracted before that field existed are
    # asked once; an empty answer is stored too, so they are not asked again.
    if product.attributes and "search_query" not in product.attributes and product.status == "active":
        try:
            fresh = await get_llm_client().extract_attributes(_extraction_text(product))
            product.attributes = {**product.attributes, "search_query": fresh.get("search_query", [])}
        except Exception:  # noqa: BLE001 — best effort; asked again next run
            pass

    # A product created without a description (e.g. the manual create
    # form, which doesn't require one) never went through create_product()/
    # parse_catalog_csv()'s own extraction call — category/tags stay unset
    # until this lazy path runs. Checked independently of the block above
    # (not just inside its try), since a product whose attrs were already
    # cached from BEFORE this backfill existed would otherwise never get
    # it: attrs stays non-None forever (never re-extracted, see this
    # function's own docstring), so the sync has to run on every call
    # until category/tags actually land, not just the one time attrs
    # itself gets computed.
    if product.attributes:
        if product.category is None and product.attributes.get("category"):
            product.category = product.attributes["category"][0]
        if product.tags is None and product.attributes.get("tags"):
            product.tags = product.attributes["tags"]

    # Full attribute extraction (tags/material/occasion/use_case) has no
    # local substitute — but category alone does (see
    # app/category_classifier.py), so an LLM outage (no attrs at all, or
    # attrs that came back without a category) doesn't have to leave
    # category unset too. The name goes in with the description and the
    # seller's own label (2026-11-15: from the description alone, earrings
    # described as "Lightweight hoops." came out as apparel and socks as
    # footwear; a product with no description never got a category).
    if product.category is None:
        seller = (product.attributes or {}).get("client_category")
        text = ". ".join(t for t in (product.name, product.description, seller) if t)
        try:
            result = await classify_category_by_embedding(await get_embedding_client().embed_document(text))
            product.category = result.labels[0]
        except Exception:  # noqa: BLE001
            pass


async def _ensure_trend_attributes(db, trend: Trend) -> None:
    """Same lazy/cached/best-effort pattern as products, run against the
    trend's own (canonicalized) name — only attributes["use_case"] is
    actually read downstream; material/occasion/etc. come back empty for
    a trend and are simply unused, not wrong.
    """
    if trend.attributes is None:
        try:
            trend.attributes = await get_llm_client().extract_attributes(trend.name)
        except Exception:  # noqa: BLE001
            pass


def _attribute_overlap(trend: Trend, product: Product) -> float:
    trend_use_cases = set((trend.attributes or {}).get("use_case", []))
    if not trend_use_cases:
        return 0.0
    product_use_cases = set((product.attributes or {}).get("use_case", []))
    return len(trend_use_cases & product_use_cases) / len(trend_use_cases)


def _category_match(trend: Trend, product: Product) -> float:
    if product.category and product.category in (trend.category or []):
        return 1.0
    return _ADJACENT_CATEGORY_CREDIT
