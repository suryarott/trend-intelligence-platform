"""Stock counts: the one way a product's on-hand stock is written, so every count carries when it was taken and where it came
from, and is kept in inventory_snapshots (migration 0085).

Callers: the catalogue upload and the product page ('csv', 'manual'; app/tasks/catalog.py::save_inventory and
app/routers/products.py) and the daily Shopify inventory sync ('shopify'; app/tasks/shopify_sync.py). All writes are
tenant-scoped by row-level security: the caller's session already has its organization set."""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.models import InventorySnapshot, ProductInventory

SOURCES = ("csv", "manual", "shopify")
# A count older than this is flagged on the Buy List ("stock updated N days ago" in amber): the quantity may be wrong.
STALE_AFTER_DAYS = 7  # [ASSUMPTION] a weekly buying cycle; tune once clients' update habits are known


def record_stock(inventory: ProductInventory, on_hand: int, source: str, as_of: datetime | None = None) -> InventorySnapshot:
    """Sets the product's current stock (a negative count, which Shopify reports for an oversold variant, becomes 0) with
    when and where it came from, and returns the snapshot to add to the session. Re-sending the same number is still a
    new count: it says the stock was checked again."""
    if source not in SOURCES:
        raise ValueError(f"unknown stock source {source!r}")
    as_of = as_of or datetime.now(timezone.utc)
    inventory.current_stock = max(0, int(on_hand))
    inventory.stock_as_of = as_of
    inventory.stock_source = source
    return InventorySnapshot(
        organization_id=inventory.organization_id, product_id=inventory.product_id, on_hand=int(on_hand), source=source, as_of=as_of,
    )


def clear_stock(inventory: ProductInventory) -> None:
    """The client blanked the stock figure: no count, so no date either."""
    inventory.current_stock = None
    inventory.stock_as_of = None
    inventory.stock_source = None


def stock_age_days(stock_as_of: datetime | None, today: date) -> int | None:
    """Whole days since the count was taken (0 = today), or None when there is no date."""
    if stock_as_of is None:
        return None
    return max(0, (today - stock_as_of.astimezone(timezone.utc).date()).days)
