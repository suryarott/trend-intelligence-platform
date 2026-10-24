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
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.connectors import shopify_app
from app.crypto import decrypt, encrypt
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.market_watchlist import WATCH_STATUS
from app.org_status import active_organization_ids
from app.models import Organization, Product, ProductInventory, SalesHistory, ShopifyConnection
from app.stock import record_stock
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.shopify_sync.sync_shopify_orders_task")
def sync_shopify_orders_task() -> dict:
    """Every 6h (app/worker.py): the env-configured pilot store, then every
    client's own connected store (migration 0040)."""
    return asyncio.run(_sync_all())


@celery_app.task(name="app.tasks.shopify_sync.sync_shopify_org_task")
def sync_shopify_org_task(organization_id: str) -> dict:
    """One org's connected store — the Sales Data screen's "Sync now" and
    the first sync right after connecting: orders, then stock levels."""
    org_id = uuid.UUID(organization_id)

    async def both() -> dict:
        orders = await sync_connection(org_id)
        return {**orders, "stock": await sync_inventory(org_id)}

    return asyncio.run(both())


async def _sync_all() -> dict:
    legacy = await _sync()
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    connections = {}
    for org_id in org_ids:
        result = await sync_connection(org_id)
        if not result.get("no_connection"):
            connections[str(org_id)] = result
    return {"legacy": legacy, "connections": connections}


async def sync_connection(organization_id: uuid.UUID, http_client=None) -> dict:
    """Refresh the token if it's about to expire (storing the new pair —
    Shopify retires the old one), pull orders since the last Shopify sale
    on record, and record the outcome on the connection so the Sales Data
    screen can show it. One org's failure never stops the others."""
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == organization_id))
        if conn is None or conn.status == "revoked":
            return {"no_connection": True}
        shop = conn.shop_domain
        try:
            access_token = await _access_token(db, conn, organization_id, http_client)

            cursor: date | None = await db.scalar(
                select(func.max(SalesHistory.sale_date)).where(
                    SalesHistory.organization_id == organization_id, SalesHistory.source == "shopify"
                )
            )
            rows = await shopify_app.fetch_orders(shop, access_token, cursor.isoformat() if cursor else None, http_client)
            inserted, unmatched = await _insert_sales_rows(db, organization_id, rows) if rows else (0, 0)
            await set_tenant(db, organization_id)
            conn = await db.get(ShopifyConnection, conn.id)
            # A "reconnect to share stock levels" note stays until the stock sync succeeds: orders working says nothing about it.
            conn.status, conn.last_error = "active", (INVENTORY_SCOPE_MISSING if conn.last_error == INVENTORY_SCOPE_MISSING else None)
            conn.last_synced_at = datetime.now(timezone.utc)
            await db.commit()
            return {"shop": shop, "initial_sync": cursor is None, "fetched": len(rows), "inserted": inserted,
                    "unmatched_sku_count": unmatched}
        except Exception as exc:  # noqa: BLE001 — recorded on the connection, never crashes the batch
            await db.rollback()
            await set_tenant(db, organization_id)
            conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == organization_id))
            if conn is not None:
                conn.status = "error"
                conn.last_error = str(exc)[:500]
                await db.commit()
            logger.warning("shopify sync failed for org %s: %s", organization_id, exc)
            return {"shop": shop, "error": str(exc)[:500]}


async def _access_token(db, conn: ShopifyConnection, organization_id: uuid.UUID, http_client=None) -> str:
    """The connection's access token, refreshed first if it is about to expire (the new pair is stored at once: Shopify
    retires the old one)."""
    access_token = decrypt(conn.access_token_encrypted)
    if not shopify_app.needs_refresh(conn.access_token_expires_at):
        return access_token
    if not conn.refresh_token_encrypted:
        raise shopify_app.ShopifyAuthError("Access token expired and there's no refresh token — reconnect Shopify.")
    tokens = await shopify_app.refresh(conn.shop_domain, decrypt(conn.refresh_token_encrypted), http_client)
    conn.access_token_encrypted = encrypt(tokens.access_token)
    conn.access_token_expires_at = tokens.access_token_expires_at
    conn.refresh_token_encrypted = encrypt(tokens.refresh_token) if tokens.refresh_token else None
    conn.refresh_token_expires_at = tokens.refresh_token_expires_at
    await db.commit()
    await set_tenant(db, organization_id)
    return tokens.access_token


# --- stock levels -------------------------------------------------------------------------------------------

INVENTORY_SCOPE_MISSING = "Reconnect Shopify to share stock levels: the store was connected before stock access was asked for."


@celery_app.task(name="app.tasks.shopify_sync.sync_shopify_inventory_task")
def sync_shopify_inventory_task() -> dict:
    """Daily (app/worker.py): every active client's connected store."""
    return asyncio.run(sync_all_inventory())


@track_job("sync_shopify_inventory")
async def sync_all_inventory() -> dict:
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    stores, failed = {}, 0
    for org_id in org_ids:
        result = await sync_inventory(org_id)
        if result.get("no_connection"):
            continue
        stores[str(org_id)] = result
        failed += "error" in result
    return {"stores": len(stores), "failed": failed, "results": stores}


async def sync_inventory(organization_id: uuid.UUID, http_client=None) -> dict:
    """Reads units on hand per SKU from the client's store and records each count on the matching product
    (app/stock.py), creating its inventory row if it has none. SKUs that match no product are counted, not stored. A
    store connected before read_inventory was asked for is told to reconnect (on the connection, which the Sales Data
    screen shows); its orders keep syncing. One org's failure never stops the others."""
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == organization_id))
        if conn is None or conn.status == "revoked":
            return {"no_connection": True}
        shop = conn.shop_domain
        try:
            access_token = await _access_token(db, conn, organization_id, http_client)
            stock = await shopify_app.fetch_stock(shop, access_token, http_client)
            products = {
                sku: product_id
                for product_id, sku in (
                    await db.execute(
                        select(Product.id, Product.sku).where(
                            Product.organization_id == organization_id, Product.sku.is_not(None), Product.status != WATCH_STATUS,
                        )
                    )
                ).all()
            }
            as_of = datetime.now(timezone.utc)
            recorded = 0
            for sku, on_hand in stock.items():
                product_id = products.get(sku)
                if product_id is None:
                    continue
                inventory = await db.get(ProductInventory, product_id)
                if inventory is None:
                    inventory = ProductInventory(product_id=product_id, organization_id=organization_id)
                    db.add(inventory)
                db.add(record_stock(inventory, on_hand, "shopify", as_of))
                recorded += 1
            if conn.last_error == INVENTORY_SCOPE_MISSING:
                conn.last_error = None  # reconnected with the scope
            await db.commit()
            return {"shop": shop, "skus": len(stock), "recorded": recorded, "unmatched_sku_count": len(stock) - recorded}
        except Exception as exc:  # noqa: BLE001 — recorded on the connection, never crashes the batch
            await db.rollback()
            await set_tenant(db, organization_id)
            conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == organization_id))
            message = INVENTORY_SCOPE_MISSING if isinstance(exc, shopify_app.ShopifyScopeError) else f"Stock levels: {exc}"[:500]
            if conn is not None:
                # A missing scope is the client's to fix by reconnecting; it does not stop the orders sync, so the
                # connection keeps its status. Anything else is an error like a failed orders sync.
                if not isinstance(exc, shopify_app.ShopifyScopeError):
                    conn.status = "error"
                conn.last_error = message
                await db.commit()
            logger.warning("shopify inventory sync failed for org %s: %s", organization_id, exc)
            return {"shop": shop, "error": message}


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
