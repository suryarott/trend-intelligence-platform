"""Celery task: build_client_graph (§16) — a versioned snapshot of one
org's ClientGraph.

Stored as a JSONB snapshot (categories_snapshot on ClientGraphVersion),
not a relational node/edge model — §16's own construction pseudocode
describes ClientGraph as one nested structure (categories -> products ->
attributes), not something that needs graph traversal queries. A snapshot
is the faithful, non-overengineered reading of "versioned so relevance
scores can be traced to the graph state that produced them."

[SIMPLIFICATION] §16's edge case says a client with zero products in a
category (selected at onboarding) still gets that category's node, "to
allow category-level trend relevance even before SKUs are mapped." There
is no "select your categories at onboarding" step built yet (that's a
catalog/admin feature outside this sprint's scope) — so this snapshot
only includes categories that already have >=1 product. Documented gap,
not silently dropped.
"""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select, update

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.llm import get_embedding_client
from app.org_status import active_organization_ids
from app.models import BusinessProfile, ClientGraphVersion, Organization, Product
from app.worker import celery_app


@celery_app.task(name="app.tasks.client_graph.build_client_graph_task")
def build_client_graph_task(organization_id: str) -> dict:
    return asyncio.run(_build_client_graph(organization_id))


@celery_app.task(name="app.tasks.client_graph.rebuild_all_client_graphs_task")
def rebuild_all_client_graphs_task() -> dict:
    """Convenience for backfilling/smoke-testing — the real trigger per
    §16 is event-driven (see the .delay() calls added to the product/
    business-profile mutation endpoints), not this loop.
    """
    return asyncio.run(_rebuild_all())


@track_job("build_client_graph")
async def _rebuild_all() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(active_organization_ids())).scalars().all()]
    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _build_client_graph(org_id)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, per §16's job table
            results[org_id] = {"error": str(exc)}
            failed += 1
    return {"organizations": len(org_ids), "failed": failed, "results": results}


async def _build_client_graph(organization_id: str) -> dict:
    org_uuid = uuid.UUID(organization_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)

        org = await db.get(Organization, org_uuid)
        if org is None:
            raise RuntimeError(f"Organization {organization_id} not found")
        profile = await db.get(BusinessProfile, org_uuid)

        audience_embedding = None
        if profile is not None and profile.audience_description:
            try:
                audience_embedding = await get_embedding_client().embed_document(profile.audience_description)
            except Exception:  # noqa: BLE001 — graph still builds without it
                pass

        products = (await db.execute(select(Product).where(Product.status == "active"))).scalars().all()
        by_category: dict[str, list[dict]] = {}
        for product in products:
            category = product.category or "uncategorized"
            by_category.setdefault(category, []).append(
                {"product_id": str(product.id), "name": product.name, "attributes": product.attributes or {}}
            )
        categories_snapshot = [
            {"category": category, "products": items} for category, items in by_category.items()
        ]

        latest_version = await db.scalar(
            select(ClientGraphVersion.version)
            .where(ClientGraphVersion.organization_id == org_uuid)
            .order_by(ClientGraphVersion.version.desc())
            .limit(1)
        )
        next_version = (latest_version or 0) + 1

        await db.execute(
            update(ClientGraphVersion)
            .where(ClientGraphVersion.organization_id == org_uuid, ClientGraphVersion.is_current.is_(True))
            .values(is_current=False)
        )
        graph = ClientGraphVersion(
            organization_id=org_uuid,
            version=next_version,
            audience_embedding=audience_embedding,
            geography=profile.geography if profile else None,
            price_position=(profile.price_position if profile else None) or org.price_position,
            brand_constraints=profile.brand_constraints if profile else None,
            categories_snapshot=categories_snapshot,
            is_current=True,
        )
        db.add(graph)
        await db.commit()
        return {
            "organization_id": organization_id,
            "version": next_version,
            "category_count": len(categories_snapshot),
            "product_count": len(products),
        }
