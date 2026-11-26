"""Reading a sales export from a shop system or a spreadsheet: header wording, date formats, units, promo flags.

A real orders export rarely has the exact headers "date, sku, units_sold" or ISO dates, so the same tolerance the
catalogue import has (app/tasks/catalog.py) applies here: headers are matched ignoring case and punctuation, a
handful of common names are understood, and dates may be ISO, US (10/5/2026), day-first (5/10/2026, when the file
shows it) or written out (Oct 5, 2026), with or without a time.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal

from app.catalog_fields import _plain_number

HEADER_ALIASES = {
    # date
    "date": "date", "order_date": "date", "sale_date": "date", "sales_date": "date", "day": "date", "created_at": "date",
    "created": "date", "purchase_date": "date", "invoice_date": "date", "ordered_at": "date", "transaction_date": "date",
    # sku
    "sku": "sku", "sku_code": "sku", "item_code": "sku", "product_code": "sku", "item_number": "sku", "variant_sku": "sku",
    "lineitem_sku": "sku",
    # units
    "units_sold": "units_sold", "units": "units_sold", "quantity": "units_sold", "qty": "units_sold", "qty_sold": "units_sold",
    "quantity_sold": "units_sold", "units_ordered": "units_sold", "lineitem_quantity": "units_sold", "sold": "units_sold",
    "order_quantity": "units_sold",
    # money
    "revenue": "revenue", "sales": "revenue", "net_sales": "revenue", "gross_sales": "revenue", "amount": "revenue",
    "total": "revenue", "line_total": "revenue", "sales_amount": "revenue", "total_sales": "revenue",
    "discount": "discount", "discounts": "discount", "discount_amount": "discount", "total_discount": "discount",
    # channel
    "sales_channel": "sales_channel", "channel": "sales_channel", "source": "sales_channel", "marketplace": "sales_channel",
    "sales_source": "sales_channel", "store": "sales_channel",
    # returns and promotions
    "returns": "returned_units", "returned": "returned_units", "returned_units": "returned_units", "return_qty": "returned_units",
    "returned_quantity": "returned_units", "units_returned": "returned_units", "refunded_units": "returned_units",
    "refunded_quantity": "returned_units", "qty_returned": "returned_units",
    "promo": "promo", "promotion": "promo", "promo_code": "promo", "campaign": "promo", "on_promo": "promo",
    "on_promotion": "promo", "promotion_name": "promo", "promo_flag": "promo",
}

_NO = {"", "0", "no", "n", "false", "none", "null", "-", "na", "n/a", "nil"}


def header_key(header: str) -> str:
    """"Order Item ID" / "amazon-order-id" -> "order_item_id" / "amazon_order_id": case and punctuation dropped."""
    return re.sub(r"[^a-z0-9]+", "_", (header or "").strip().lower()).strip("_")


def canonical_header(header: str) -> str:
    key = header_key(header)
    return HEADER_ALIASES.get(key, key)


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _date_part(raw: str) -> str:
    """"2026-10-05T14:30:00Z" / "2026-10-05 14:30" / "10/5/2026 2:30 PM" -> the date text only."""
    return re.split(r"[T\s](?=\d{1,2}:\d{2})", raw.strip(), maxsplit=1)[0].strip()


def _slash_date_evidence(raw_dates: list[str]) -> tuple[bool, bool]:
    """(some first number is above 12, some second number is above 12) across the slash dates of a file."""
    first_gt_12 = second_gt_12 = False
    for raw in raw_dates:
        m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})$", _date_part(raw))
        if not m:
            continue
        first_gt_12 |= int(m.group(1)) > 12
        second_gt_12 |= int(m.group(2)) > 12
    return first_gt_12, second_gt_12


def detect_day_first(raw_dates: list[str]) -> bool:
    """For slash dates: True when the file proves it is day-first (some first number is above 12), False otherwise
    (US month-first, the default market). A file that cannot show it is read as month-first."""
    first_gt_12, second_gt_12 = _slash_date_evidence(raw_dates)
    return first_gt_12 and not second_gt_12


def resolve_day_first(raw_dates: list[str], market: str) -> bool:
    """Like detect_day_first, but a file that cannot show its order is read the way the market writes dates: day-first
    in India (05/10/2026 is 5 October), month-first in the US."""
    first_gt_12, second_gt_12 = _slash_date_evidence(raw_dates)
    if first_gt_12 != second_gt_12:
        return first_gt_12
    return market.upper() == "IN"


def parse_sale_date(raw: str, day_first: bool = False) -> date | None:
    text = _date_part(raw or "")
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    m = re.match(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})$", text)
    if m:
        a, b, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        year += 2000 if year < 100 else 0
        day, month = (a, b) if day_first else (b, a)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    cleaned = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text, flags=re.I).replace(",", " ")
    cleaned = re.sub(r"[-/.]", " ", cleaned)  # "5-Oct-2026", "Oct.5.2026": the month is spelled, so these are only separators
    for fmt in ("%b %d %Y", "%B %d %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(" ".join(cleaned.split()), fmt).date()
        except ValueError:
            pass
    return None


UNITS_MAX = 10_000_000  # one row; a day's rows for a SKU are summed into an Integer column, and past it the whole upload failed


def parse_units(raw: str, label: str = "units sold") -> int:
    """A whole, non-negative number of units: "12", "1,200", "12.0". Raises ValueError otherwise."""
    text = _plain_number((raw or "").strip())
    try:
        number = Decimal(text)
    except Exception:  # noqa: BLE001
        raise ValueError(f"{label} '{raw}' is not a number") from None
    if not number.is_finite() or number < 0 or number != number.to_integral_value():
        raise ValueError(f"{label} '{raw}' is not a non-negative whole number")
    if number > UNITS_MAX:
        raise ValueError(f"{label} '{raw}' is too large")
    return int(number)


def parse_promo(raw: str | None) -> str | None:
    """A promotion label, or None when the cell says there was none ("", "0", "no", "false"...)."""
    text = (raw or "").strip()
    if text.lower() in _NO:
        return None
    return text[:80] if text.lower() not in {"1", "yes", "y", "true", "x"} else "yes"
