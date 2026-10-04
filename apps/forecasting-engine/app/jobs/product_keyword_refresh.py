"""Per-product DataForSEO keyword refresh (docs/FORECASTING_ENGINE_PLAN.md
§4's "always request max batch size", applied to real product names rather
than only the hand-picked category keyword lists).

Before this job existed, no code path in this service ever looked up
search-volume for a product's own name — app/jobs/demand_signal.py's
"product" cold-start tier (a product WITH an active trend mapping) still
only ever fed it category-level keywords, identical to what the
"category" fallback tier gets. This job closes that gap: gather every
product name across every org into one deduped list and hand the whole
thing to app/keyword_cache.get_search_volume() in a single call, so the
connector's own 1000-keyword-per-task chunking (app/connectors/
dataforseo_clickstream.py) does real batching instead of firing one tiny
task per product — the same fix already applied to
app/jobs/category_popularity.py's own keyword list.

Read-only against `products` (app_forecasting has SELECT only, RLS-scoped
— same set_tenant()-per-org loop as demand_signal.py's _all_org_ids()
chicken-and-egg fix). The actual write is get_search_volume()'s own
cache-population path into keyword_search_volume — this job doesn't touch
that table directly, same as category_popularity.py never did either.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.db import active_organizations, organizations, products, session, set_tenant
from app.jobs import track_job
from app.keyword_cache import get_search_volume
from app.product_keywords import keyword_for_product


async def _all_org_ids() -> list[str]:
    async with session() as db:
        rows = (await db.execute(active_organizations())).scalars().all()
    return [str(r) for r in rows]


async def _all_product_keywords() -> set[str]:
    keywords: set[str] = set()
    for org_id in await _all_org_ids():
        async with session() as db:
            await set_tenant(db, org_id)
            names = (await db.execute(select(products.c.name).where(products.c.status == "active"))).scalars().all()
        for name in names:
            keyword = keyword_for_product(name)
            if keyword:
                keywords.add(keyword)
    return keywords


@track_job("product_keyword_refresh")
async def run_product_keyword_refresh() -> dict:
    keywords = sorted(await _all_product_keywords())
    # get_search_volume() dedupes against its own 7-day cache before
    # spending anything — a product whose name was already fetched this
    # week (e.g. by an earlier demand-signal run once that job consumes
    # this data) costs nothing here, only genuine misses do.
    volumes = await get_search_volume(keywords)
    # get_search_volume() returns fresh-cache-hits + newly-fetched combined
    # (it doesn't expose which is which) — this is "how many keywords now
    # have data available", not "how many cost a fresh API call this run".
    return {
        "products_considered": len(keywords),
        "keywords_with_data": len(volumes),
    }


def run_product_keyword_refresh_sync() -> dict:
    return asyncio.run(run_product_keyword_refresh())
