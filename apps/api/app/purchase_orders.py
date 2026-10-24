"""Orders on the way: which of a client's open purchase orders still count toward a product's stock (migration 0086).

A restock quantity is worked out from the stock position, not stock on hand alone: what is on the shelf plus what has
been ordered and not yet arrived. Otherwise the week after an order is placed the Buy List asks for it again.

The one judgement here: an open order counts as on the way until a stock count dated on or after its expected day
arrives (app/stock.py). Such a count should already include the delivery, so counting the order as well would count the
same units twice; the order is then shown as "should be in your stock count now: mark it received". An order that is
late with no newer count keeps counting (it is presumably still coming) and is shown as late.

Pure rules plus one loader; tenant-scoped by row-level security (the caller's session has its organization set)."""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.models import PurchaseOrder

OPEN = "open"
STATES = ("on_the_way", "late", "in_stock_count")


def order_state(expected_on: date, stock_as_of: datetime | None, today: date) -> str:
    """on_the_way      not due yet, and counted
    late            due already, no stock count since: still counted (presumably still coming)
    in_stock_count  a stock count dated on or after the expected day exists: assumed delivered, not counted again"""
    if stock_as_of is not None and stock_as_of.astimezone(timezone.utc).date() >= expected_on:
        return "in_stock_count"
    return "late" if expected_on < today else "on_the_way"


def counted_on_order(orders: list[PurchaseOrder], stock_as_of: datetime | None, today: date) -> int:
    """Units of these open orders that count toward the stock position."""
    return sum(o.qty for o in orders if o.status == OPEN and order_state(o.expected_on, stock_as_of, today) != "in_stock_count")


async def open_orders_by_product(db, product_ids: list[uuid.UUID] | None = None) -> dict[uuid.UUID, list[PurchaseOrder]]:
    query = select(PurchaseOrder).where(PurchaseOrder.status == OPEN).order_by(PurchaseOrder.expected_on)
    if product_ids is not None:
        query = query.where(PurchaseOrder.product_id.in_(product_ids))
    out: dict[uuid.UUID, list[PurchaseOrder]] = {}
    for order in (await db.execute(query)).scalars().all():
        out.setdefault(order.product_id, []).append(order)
    return out
