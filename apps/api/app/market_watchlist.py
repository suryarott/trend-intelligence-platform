"""A client's hidden "market ideas": the products of their industries
(app/market_ideas.py) stored as products with source 'industry_watch' and
status 'watchlist', so the existing pipeline (mapping -> relevance ->
opportunities) scores trends against them too. That is how a gym-equipment
client sees a creatine trend although creatine is not in their catalogue.

They are not catalogue: the product list, counts, enrichment, client graph and
forecasting engine only read status 'active'. Only the mapping step, and
therefore opportunity explanations, include WATCH_STATUS.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select

from app.llm import get_embedding_client
from app.market_ideas import INDUSTRY_IDEAS, search_query
from app.models import Product, TrendProductMapping
from app.opportunity_cleanup import expire_orphaned_opportunities

WATCH_SOURCE = "industry_watch"
WATCH_STATUS = "watchlist"


async def sync_watchlist(db, organization_id: uuid.UUID, industries: list[str]) -> dict:
    """Make the org's market-idea products match `industries`. The caller has
    set the tenant and commits. Safe to repeat: existing ideas are kept."""
    wanted: dict[str, tuple[str, str]] = {}
    for industry in industries:
        for name, category, description in INDUSTRY_IDEAS.get(industry, []):
            wanted.setdefault(name, (category, description))

    existing = {
        p.name: p
        for p in (
            await db.execute(
                select(Product).where(Product.organization_id == organization_id, Product.source == WATCH_SOURCE)
            )
        ).scalars()
    }

    gone = [p.id for name, p in existing.items() if name not in wanted]
    expired = 0
    if gone:
        await db.execute(delete(TrendProductMapping).where(TrendProductMapping.product_id.in_(gone)))
        await db.execute(delete(Product).where(Product.id.in_(gone)))
        # Opportunities that existed only because of the removed ideas leave the board now,
        # not at the next scoring run.
        expired = await expire_orphaned_opportunities(db, organization_id)

    added = 0
    for name, (category, description) in wanted.items():
        if name in existing:
            if not (existing[name].attributes or {}).get("search_query"):  # ideas saved before this field existed
                existing[name].attributes = {**(existing[name].attributes or {}), "search_query": [search_query(name)]}
            continue
        try:
            embedding = await get_embedding_client().embed_document(description)
        except Exception:  # noqa: BLE001 — the mapping step fills a missing embedding in later
            embedding = None
        # attributes is set (not None) so the mapping step doesn't pay for an LLM
        # attribute extraction per idea; ideas are matched on meaning + category.
        db.add(
            Product(
                organization_id=organization_id, name=name, description=description, category=category,
                source=WATCH_SOURCE, status=WATCH_STATUS, description_embedding=embedding,
                attributes={"search_query": [search_query(name)]},
            )
        )
        added += 1
    await db.flush()
    return {"added": added, "removed": len(gone), "opportunities_expired": expired}
