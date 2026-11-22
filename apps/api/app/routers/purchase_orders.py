"""Orders on the way: the client marks an order placed from the Buy List, and later received or cancelled (migration 0086).

  GET  /purchase-orders                    open orders (with closed ones too on request), each with whether it still counts
  GET  /purchase-orders/export.csv         the open orders as a spreadsheet, optionally one supplier's (app/purchase_order_export.py)
  GET  /purchase-orders/export.pdf         the same as a printable purchase order, one per supplier
  POST /purchase-orders                    "Mark as ordered" (editors)
  POST /purchase-orders/{id}/receive       it arrived; by default its units are added to the stock figure unless Shopify
                                           keeps the stock or a newer stock count already includes it (editors)
  POST /purchase-orders/{id}/cancel        it was called off (editors)

Every change recomputes that product's recommendation at once (app/tasks/purchase_recommendation.py::recompute_products),
so the Buy List shows what still needs ordering without waiting for the 2-hourly run. Advisory only: nothing here sends an
order to a supplier."""

from __future__ import annotations

import logging
import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.catalog_fields import SUPPLIER_MAX, clean_supplier
from app.db import get_db
from app.market_watchlist import WATCH_STATUS
from app.models import Organization, Product, ProductInventory, PurchaseOrder, PurchaseRecommendation
from app.outcome_ledger import best_recommendation
from app.product_forecasts import today_utc
from app.purchase_order_export import OrderLine, render_csv, render_pdf, supplier_matches
from app.purchase_orders import OPEN, order_state
from app.routers.forecasting import _file_part, org_currency
from app.stock import record_stock
from app.tasks.purchase_recommendation import recompute_products

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/purchase-orders", tags=["purchase-orders"])

MAX_EXPECTED_DAYS = 730  # an expected date further out than two years is a typo


class PurchaseOrderIn(BaseModel):
    product_id: uuid.UUID
    qty: int = Field(gt=0, le=10_000_000)
    expected_on: date | None = None  # none = today + the product's lead time
    supplier: str | None = Field(default=None, max_length=SUPPLIER_MAX)

    @field_validator("supplier")
    @classmethod
    def _supplier(cls, v):
        return clean_supplier(v)


class ReceiveIn(BaseModel):
    received_on: date | None = None  # none = today
    add_to_stock: bool | None = None  # none = decide (see receive_order)


class PurchaseOrderOut(BaseModel):
    id: uuid.UUID
    product_id: uuid.UUID
    product_name: str
    sku: str | None
    qty: int
    supplier: str | None
    placed_on: date
    expected_on: date
    status: str  # open | received | cancelled
    received_on: date | None
    recommended_qty: int | None
    state: str | None  # open orders only: on_the_way | late | in_stock_count (app/purchase_orders.py)
    counted: bool  # counts toward the stock position the Buy List works from


def _out(order: PurchaseOrder, product: Product | None, inv: ProductInventory | None, today: date) -> PurchaseOrderOut:
    state = order_state(order.expected_on, inv.stock_as_of if inv else None, today) if order.status == OPEN else None
    return PurchaseOrderOut(
        id=order.id, product_id=order.product_id, product_name=product.name if product else "(removed)", sku=product.sku if product else None,
        qty=order.qty, supplier=order.supplier, placed_on=order.placed_on, expected_on=order.expected_on, status=order.status,
        received_on=order.received_on, recommended_qty=order.recommended_qty, state=state, counted=state in ("on_the_way", "late"),
    )


async def _recompute(organization_id: uuid.UUID, product_id: uuid.UUID) -> None:
    """Best effort: the order itself is saved either way, and the 2-hourly run recomputes everything."""
    try:
        await recompute_products(organization_id, [product_id])
    except Exception:  # noqa: BLE001
        logger.exception("recomputing the recommendation for product %s failed; the next scheduled run will", product_id)


@router.get("", response_model=list[PurchaseOrderOut])
async def list_orders(
    include_closed: bool = Query(False, description="Also list received and cancelled orders (the latest 200)"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[PurchaseOrderOut]:
    query = select(PurchaseOrder).order_by(PurchaseOrder.status != OPEN, PurchaseOrder.expected_on, PurchaseOrder.created_at)
    if not include_closed:
        query = query.where(PurchaseOrder.status == OPEN)
    orders = (await db.execute(query.limit(500 if not include_closed else 200))).scalars().all()
    ids = list({o.product_id for o in orders})
    products = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_(ids)))).scalars().all()} if ids else {}
    inventories = {i.product_id: i for i in (await db.execute(select(ProductInventory).where(ProductInventory.product_id.in_(ids)))).scalars().all()} if ids else {}
    today = today_utc()
    return [_out(o, products.get(o.product_id), inventories.get(o.product_id), today) for o in orders]


def _order_line(order: PurchaseOrder, product: Product | None, inv: ProductInventory | None) -> OrderLine:
    return OrderLine(
        supplier=order.supplier, sku=product.sku if product else None, product_name=product.name if product else "(removed)",
        qty=order.qty, placed_on=order.placed_on, expected_on=order.expected_on,
        unit_cost=float(inv.unit_cost) if inv is not None and inv.unit_cost is not None else None,
    )


async def _export_lines(db: AsyncSession, supplier: str | None) -> list[OrderLine]:
    """The open orders to export (only `supplier`'s when given), soonest expected first; 404 when there are none."""
    query = select(PurchaseOrder).where(PurchaseOrder.status == OPEN).order_by(PurchaseOrder.expected_on, PurchaseOrder.created_at)
    orders = [o for o in (await db.execute(query)).scalars().all() if supplier is None or supplier_matches(o.supplier, supplier)]
    if not orders:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "There are no open orders to export.")
    ids = list({o.product_id for o in orders})
    products = {p.id: p for p in (await db.execute(select(Product).where(Product.id.in_(ids)))).scalars().all()}
    inventories = {i.product_id: i for i in (await db.execute(select(ProductInventory).where(ProductInventory.product_id.in_(ids)))).scalars().all()}
    return [_order_line(o, products.get(o.product_id), inventories.get(o.product_id)) for o in orders]


def _attachment(supplier: str | None, extension: str) -> dict[str, str]:
    return {"Content-Disposition": f'attachment; filename="purchase-orders-{_file_part(supplier)}{today_utc().isoformat()}.{extension}"'}


SUPPLIER_QUERY = Query(None, description="Only this supplier's orders; empty = the orders with no supplier set")


@router.get("/export.csv")
async def export_orders_csv(
    supplier: str | None = SUPPLIER_QUERY,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    lines = await _export_lines(db, supplier)
    return Response(content=render_csv(lines), media_type="text/csv; charset=utf-8", headers=_attachment(supplier, "csv"))


@router.get("/export.pdf")
async def export_orders_pdf(
    supplier: str | None = SUPPLIER_QUERY,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    lines = await _export_lines(db, supplier)
    org = await db.get(Organization, current_user.organization_id)
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    currency = await org_currency(db, current_user.organization_id)
    content = await run_in_threadpool(render_pdf, lines, org.name, currency, today_utc())  # CPU-bound: keep the event loop free
    return Response(content=content, media_type="application/pdf", headers=_attachment(supplier, "pdf"))


@router.post("", response_model=PurchaseOrderOut, status_code=status.HTTP_201_CREATED)
async def create_order(
    payload: PurchaseOrderIn,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderOut:
    product = await db.get(Product, payload.product_id)
    if product is None or product.status == WATCH_STATUS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    today = today_utc()
    inv = await db.get(ProductInventory, product.id)
    expected = payload.expected_on or today + timedelta(days=(inv.lead_time_days or 0) if inv else 0)
    if expected < today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The expected arrival date cannot be in the past.")
    if (expected - today).days > MAX_EXPECTED_DAYS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The expected arrival date is more than two years away.")
    recs = (await db.execute(select(PurchaseRecommendation).where(PurchaseRecommendation.product_id == product.id))).scalars().all()
    best = best_recommendation(list(recs))
    order = PurchaseOrder(
        organization_id=current_user.organization_id, product_id=product.id, qty=payload.qty,
        supplier=payload.supplier if payload.supplier is not None else (inv.supplier if inv else None),
        placed_on=today, expected_on=expected, status=OPEN, recommended_qty=best.recommended_qty if best else None,
        created_by=current_user.user_id,
    )
    db.add(order)
    await db.flush()
    out = _out(order, product, inv, today)
    await db.commit()
    await _recompute(current_user.organization_id, product.id)
    return out


async def _open_order(db: AsyncSession, order_id: uuid.UUID) -> PurchaseOrder:
    order = await db.get(PurchaseOrder, order_id)
    if order is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Order not found")
    if order.status != OPEN:
        raise HTTPException(status.HTTP_409_CONFLICT, f"This order is already {order.status}.")
    return order


@router.post("/{order_id}/receive", response_model=PurchaseOrderOut)
async def receive_order(
    order_id: uuid.UUID,
    payload: ReceiveIn | None = None,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderOut:
    """The order arrived. Unless told otherwise its units are added to the stock figure, except when Shopify keeps the stock
    (the next daily count includes them) or a stock count dated on or after its expected day exists (it already does)."""
    payload = payload or ReceiveIn()
    order = await _open_order(db, order_id)
    today = today_utc()
    received = payload.received_on or today
    if received < order.placed_on or received > today:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The arrival date must be between the day it was ordered and today.")
    inv = await db.get(ProductInventory, order.product_id)
    add = payload.add_to_stock
    if add is None:
        add = inv is None or (inv.stock_source != "shopify" and order_state(order.expected_on, inv.stock_as_of, today) != "in_stock_count")
    if add:
        if inv is None:
            inv = ProductInventory(product_id=order.product_id, organization_id=order.organization_id)
            db.add(inv)
        db.add(record_stock(inv, (inv.current_stock or 0) + order.qty, "manual"))
    order.status, order.received_on = "received", received
    await db.flush()
    out = _out(order, await db.get(Product, order.product_id), inv, today)
    await db.commit()
    await _recompute(current_user.organization_id, order.product_id)
    return out


@router.post("/{order_id}/cancel", response_model=PurchaseOrderOut)
async def cancel_order(
    order_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> PurchaseOrderOut:
    order = await _open_order(db, order_id)
    order.status = "cancelled"
    await db.flush()
    out = _out(order, await db.get(Product, order.product_id), await db.get(ProductInventory, order.product_id), today_utc())
    await db.commit()
    await _recompute(current_user.organization_id, order.product_id)
    return out


__all__ = ["router"]
