"""Marketplace seller reports read as they are downloaded, so an Amazon.in or Flipkart seller needs no spreadsheet work.

A report is recognised from its header row alone (detect_marketplace_report) and its columns are read through a fixed
preset, not the general header aliases: a GST report has many date and amount columns, and only the named ones mean
what the sales import needs.

Marketplace rows are kept per order line, not per day (app/tasks/sales.py). The reports are downloaded by period and
a later period repeats earlier order dates (a November return of an October order), so replacing whole days, as the
plain sales import does, would wipe sales out. Keyed by order line, a re-download replaces only the lines it carries:
the same idea as the Shopify sync's line-item key (app/tasks/shopify_sync.py).

Sources for the columns (checked 2026-11-22):
- Amazon All Orders report (Seller Central > Reports > Fulfillment > All Orders), the attribute list of
  GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL:
  https://pt-br-group.readme.io/amazon-latam/v1-Mexico/docs/atributos-de-los-order-tracking-reports
- Flipkart Seller Hub Sales Report (Reports > Tax reports > Sales Report, the "Sales Report" sheet saved as CSV):
  https://www.cadeveshthakur.com/e-commerce-transactions/flipkart/how-to-get-your-flipkart-monthly-sales-report-for-gst-return/
  https://www.caworksuite.in/blog/flipkart-report-to-gstr-1/
GUESSES, not stated by those sources and to be checked against a real file: Flipkart has a "SKU" column (the sources
name FSN); Flipkart return and cancellation quantities and amounts may be negative (handled either way, by sign_free);
Amazon's item-price is the line total and item-promotion-discount may be negative; Amazon's cancelled status is
spelled "Cancelled".
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.sales_fields import header_key

SALE = "sale"
RETURN = "return"


@dataclass(frozen=True)
class LineEvent:
    """What one report row does to its order line: `family` is SALE (units sold) or RETURN (units sent back),
    `sign` adds (+1), takes back (-1) or adds nothing (0, a cancelled Amazon line)."""

    line_id: str
    family: str
    sign: int


@dataclass(frozen=True)
class MarketplaceReport:
    name: str
    signature: frozenset[str]  # header keys that must all be present
    columns: dict[str, str]  # header key -> sales field
    column_prefixes: tuple[tuple[str, str], ...]  # header key prefix -> sales field, for headings with a long tail
    default_channel: str
    classify: Callable[[dict], LineEvent]

    def field_for(self, header: str) -> str | None:
        """The sales field a heading feeds, or None when the import does not read that column."""
        key = header_key(header)
        if key in self.columns:
            return self.columns[key]
        return next((field for prefix, field in self.column_prefixes if key.startswith(prefix)), None)


def sign_free(raw: str) -> str:
    """"-2" / "(2)" / "2" -> "2": the sign of a marketplace cell is carried by the row's event, not by the number."""
    text = (raw or "").strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    return text.lstrip("-").strip()


def _required(row: dict, field: str, label: str) -> str:
    value = (row.get(field) or "").strip()
    if not value:
        raise ValueError(f"missing {label}")
    return value


def _classify_amazon(row: dict) -> LineEvent:
    order_id = _required(row, "line_id", "amazon-order-id")
    statuses = {(row.get("order_status") or "").strip().lower(), (row.get("item_status") or "").strip().lower()}
    sign = 0 if "cancelled" in statuses else 1
    return LineEvent(line_id=f"{order_id}:{(row.get('sku') or '').strip()}", family=SALE, sign=sign)


_FLIPKART_EVENTS = {
    "sale": (SALE, 1),
    "cancellation": (SALE, -1),
    "return": (RETURN, 1),
    "return_cancellation": (RETURN, -1),
}


def _classify_flipkart(row: dict) -> LineEvent:
    item_id = _required(row, "line_id", "Order Item ID")
    raw_event = _required(row, "event", "Event Type")
    event = _FLIPKART_EVENTS.get(header_key(raw_event))
    if event is None:
        raise ValueError(f"Event Type '{raw_event}' is not Sale, Cancellation, Return or Return Cancellation")
    family, sign = event
    return LineEvent(line_id=f"{item_id}:{family}", family=family, sign=sign)


AMAZON_ALL_ORDERS = MarketplaceReport(
    name="amazon_all_orders",
    signature=frozenset({"amazon_order_id", "purchase_date", "order_status", "sku", "quantity"}),
    columns={
        "purchase_date": "date",
        "sku": "sku",
        "quantity": "units_sold",
        "item_price": "revenue",
        "item_promotion_discount": "discount",
        "sales_channel": "sales_channel",
        "promotion_ids": "promo",
        "amazon_order_id": "line_id",
        "order_status": "order_status",
        "item_status": "item_status",
    },
    column_prefixes=(),
    default_channel="Amazon.in",
    classify=_classify_amazon,
)

FLIPKART_SALES_REPORT = MarketplaceReport(
    name="flipkart_sales_report",
    signature=frozenset({"order_item_id", "event_type", "item_quantity", "order_date"}),
    columns={
        "order_date": "date",
        "sku": "sku",
        "item_quantity": "units_sold",
        "total_discount": "discount",
        "order_item_id": "line_id",
        "event_type": "event",
    },
    # "Price after discount (Price before discount-Total discount)": the parenthesis wording is not confirmed.
    column_prefixes=(("price_after_discount", "revenue"),),
    default_channel="Flipkart",
    classify=_classify_flipkart,
)

REPORTS = (AMAZON_ALL_ORDERS, FLIPKART_SALES_REPORT)


def detect_marketplace_report(fieldnames: list[str]) -> MarketplaceReport | None:
    """The marketplace report whose signature columns the header row carries, or None for any other sales file."""
    keys = {header_key(h) for h in fieldnames if h}
    return next((report for report in REPORTS if report.signature <= keys), None)
