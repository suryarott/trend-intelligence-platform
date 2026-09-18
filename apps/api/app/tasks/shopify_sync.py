"""Celery task: Sprint 13 (docs/FORECASTING_ENGINE_PLAN.md) — syncs order
history from the single configured Shopify store
(app/connectors/shopify.py) into `sales_history`, for the one org
`settings.shopify_organization_id` names.

Incremental cursor is `max(sale_date) WHERE source='shopify'` for that
org — no separate "last synced at" state table: sales_history already
records exactly what's needed to resume, and a plain date (not a precise
watermark) is fine here since `sales_history.external_id` (migration
0027) makes re-fetching the same day's orders on every run idempotent
rather than something the cursor has to avoid perfectly. First run (no
prior Shopify rows for this org) has no cursor — `created_at_min=None`
fetches Shopify's full order history, which is what "the connector's
initial sync" (Sprint 13's acceptance criteria) means.

SKU resolution mirrors app/tasks/sales.py's CSV path exactly (same
graceful degradation: a line item whose SKU matches no product yet is
still kept, product_id NULL, not dropped) — deliberately the same
function, not a re-implementation, so both ingestion paths treat an
unmatched SKU identically.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.models import Product, SalesHistory
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.shopify_sync.sync_shopify_orders_task")
def sync_shopify_orders_task() -> dict:
    return asyncio.run(_sync())


async def _sync() -> dict:
    if not settings.shopify_connector_enabled:
        return {"skipped_disabled": True}
    from app.connectors.shopify import ShopifyConnector

    try:
        connector = ShopifyConnector()
    except RuntimeError as exc:
        logger.info("shopify: %s", exc)
        return {"skipped_disabled": True, "reason": str(exc)}

    organization_id = uuid.UUID(settings.shopify_organization_id)

    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)

        cursor: date | None = await db.scalar(
            select(func.max(SalesHistory.sale_date)).where(
                SalesHistory.organization_id == organization_id, SalesHistory.source == "shopify"
            )
        )
        created_at_min = cursor.isoformat() if cursor else None
        is_initial_sync = cursor is None

        rows = await connector.fetch_orders(created_at_min=created_at_min)
        if not rows:
            return {"initial_sync": is_initial_sync, "fetched": 0, "inserted": 0}

        inserted, unmatched = await _insert_sales_rows(db, organization_id, rows)
        return {"initial_sync": is_initial_sync, "fetched": len(rows), "inserted": inserted, "unmatched_sku_count": unmatched}


async def _insert_sales_rows(db, organization_id: uuid.UUID, rows: list[dict]) -> tuple[int, int]:
    """The DB half of a sync, split out from _sync() so it's testable
    against synthetic rows without a live Shopify account
    (scripts/shopify_sync_smoke_test.py) — everything above this line
    needs real credentials to exercise; everything at and below it
    doesn't. Returns (inserted_count, unmatched_sku_count).
    """
    sku_to_product_id = {
        row.sku: row.id
        for row in (
            await db.execute(
                select(Product.id, Product.sku).where(
                    Product.organization_id == organization_id, Product.sku.is_not(None)
                )
            )
        ).all()
    }

    stmt = pg_insert(SalesHistory).values(
        [
            {
                "organization_id": organization_id,
                "product_id": sku_to_product_id.get(r["sku"]),
                "sku": r["sku"],
                "sale_date": r["date"],
                "units_sold": r["units_sold"],
                "revenue": r["revenue"],
                "discount": r["discount"],
                "sales_channel": r["sales_channel"],
                "source": "shopify",
                "external_id": r["external_id"],
            }
            for r in rows
        ]
    )
    # Migration 0027's own dedup key — re-fetching an already-synced line
    # item (the cursor's own overlap, or a retried run) is a no-op, not a
    # duplicate row. index_where must match that migration's partial
    # index's predicate exactly, or Postgres can't infer it from bare
    # column names alone (a bare ON CONFLICT (source, external_id) only
    # matches a FULL unique constraint on those columns, not a partial
    # one) — same idiom apps/ingestion-engine's own db.py already uses for
    # staged_raw_signals' identical dedup shape.
    stmt = stmt.on_conflict_do_nothing(
        index_elements=["source", "external_id"], index_where=SalesHistory.external_id.is_not(None)
    )
    result = await db.execute(stmt)
    await db.commit()

    unmatched = sum(1 for r in rows if r["sku"] not in sku_to_product_id)
    return result.rowcount, unmatched
