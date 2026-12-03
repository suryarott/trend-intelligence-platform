"""Validation shared by the manual product form and the catalog CSV
import, so both paths accept exactly the same values."""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from app.llm import CATEGORY_TAXONOMY

MAX_SKU_LENGTH = 100
MAX_URL_LENGTH = 2000


# --- reading a spreadsheet export --------------------------------------------
# Files "saved as CSV" by Excel are not always UTF-8 with commas: on Windows "CSV (Comma delimited)" is
# cp1252, and in much of the world the separator is a semicolon because the decimal mark is a comma.


def decode_csv_bytes(raw: bytes) -> str:
    """UTF-8 (with or without the BOM Excel adds), else Windows-1252, else Latin-1. Never raises: a
    stray byte in a product name must not block a whole upload."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def sniff_delimiter(text: str) -> str:
    """The separator of a CSV, from its header line: the one of , ; tab | that occurs most outside quotes
    (comma wins ties and is the answer for a one-column file)."""
    header = next((line for line in text.splitlines() if line.strip()), "")
    counts = {d: 0 for d in (",", ";", "\t", "|")}
    quoted = False
    for ch in header:
        if ch == '"':
            quoted = not quoted
        elif not quoted and ch in counts:
            counts[ch] += 1
    best = max(counts, key=lambda d: (counts[d], d == ","))
    return best if counts[best] > 0 else ","


def clean_sku(value: str | None) -> str | None:
    sku = (value or "").strip()
    if not sku:
        return None
    if len(sku) > MAX_SKU_LENGTH:
        raise ValueError(f"SKU longer than {MAX_SKU_LENGTH} characters")
    return sku


FSN = re.compile(r"^[A-Z0-9]{16}$")  # Flipkart's product id, as in its links (`pid=`) and Seller Hub


def clean_fsn(value: str | None) -> str | None:
    """A Flipkart FSN in upper case, None when blank; anything else is refused (a wrong id would silently never match)."""
    fsn = (value or "").strip().upper()
    if not fsn:
        return None
    if not FSN.match(fsn):
        raise ValueError("flipkart_fsn must be Flipkart's 16-character product id (FSN), letters and digits only")
    return fsn


def clean_image_url(value: str | None) -> str | None:
    """http(s) only — the URL is rendered as an <img src> in every
    teammate's browser, so javascript:/data: URLs are refused."""
    url = (value or "").strip()
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or len(url) > MAX_URL_LENGTH:
        raise ValueError("image_url must be an http(s) URL")
    return url


# Labels sellers commonly use for a taxonomy category.
_CATEGORY_ALIASES = {"home_kitchen": "home", "pets": "pet_supplies", "pet": "pet_supplies", "pet_products": "pet_supplies"}


def split_category(value: str | None) -> tuple[str | None, str | None]:
    """A client-supplied category -> (taxonomy_category, client_category).

    Matching, relevance and forecasting all key off CATEGORY_TAXONOMY
    (app/llm.py), so a value that is one of those keys is used directly.
    Anything else ("Men's Running", "Serums") is the client's own label:
    kept for display in attributes["client_category"], while the taxonomy
    category still comes from attribute extraction.
    """
    raw = (value or "").strip()
    if not raw:
        return None, None
    key = raw.lower().replace(" & ", "_").replace(" ", "_").replace("-", "_")
    key = _CATEGORY_ALIASES.get(key, key)
    if key in CATEGORY_TAXONOMY:
        return key, None
    return None, raw


# --- numbers (price, stock, sales rate, lead time, MOQ) --------------------
# Spreadsheet exports carry "$22.00", "1,200" and "21 days"; accept those.


_CURRENCY_WORD = re.compile(r"^(?:rs\.?|inr|usd|eur|gbp)|(?:rs\.?|inr|usd|eur|gbp)$", re.I)
# The largest amount or count a file may give: prices are stored as Numeric(10, 2) and counts as Integer, and one value past
# the column's limit used to fail the whole upload with a database error instead of that one row.
NUMBER_MAX = Decimal(99_999_999)
LEAD_TIME_MAX_DAYS = 730


# Thousands groups: 1,200,000, or the Indian lakh grouping 1,00,000 / 12,34,567. "1,2,3" is neither (it was read as 123).
_COMMA_GROUPED = re.compile(r"-?(\d{1,3}(,\d{3})+|\d{1,2}(,\d{2})+,\d{3})")
_DOT_GROUPED = re.compile(r"-?\d{1,3}(\.\d{3})+")


def _plain_number(raw: str) -> str:
    """"1,200" -> 1200, "89,50" -> 89.50, "1.200,50" -> 1200.50, "1,200,000" -> 1200000, "1,00,000" -> 100000: a comma
    followed by one or two digits at the end is a decimal mark; otherwise the separators must group the digits in threes (or
    the Indian way), else the text comes back as it is, which no caller reads as a number ("1,2,3").
    Currency signs and codes go first: "$12", "\u20b91,299", "Rs. 1,299", "1299 INR"."""
    text = _CURRENCY_WORD.sub("", re.sub(r"[\s$\u20ac\u00a3\u20b9]", "", raw))
    if "," not in text:
        return text
    head, _, tail = text.rpartition(",")
    if "." in text and text.rfind(",") > text.rfind("."):  # 1.200,50: dots are thousands separators
        return head.replace(".", "") + "." + tail if _DOT_GROUPED.fullmatch(head) else text
    if "." not in text and len(tail) in (1, 2) and "," not in head:  # 89,50 / 12,5: decimal comma
        return head + "." + tail
    integer, dot, fraction = text.partition(".")
    return integer.replace(",", "") + dot + fraction if _COMMA_GROUPED.fullmatch(integer) else text


def _number(value, label: str) -> Decimal | None:
    text = _plain_number("" if value is None else str(value))
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{label} '{value}' is not a number") from None
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label} '{value}' must be zero or more")
    if number > NUMBER_MAX:
        raise ValueError(f"{label} '{value}' is too large")
    return number


def clean_price(value) -> Decimal | None:
    number = _number(value, "price")
    return None if number is None else number.quantize(Decimal("0.01"))


# A launch date this far back is a typo, and one this far ahead is not a plan yet (the forecast looks 12 weeks ahead).
LAUNCH_DATE_EARLIEST = date(2000, 1, 1)
LAUNCH_DATE_MAX_AHEAD = timedelta(days=730)


def check_launch_date(value: date | None, today: date) -> date | None:
    """A product's launch date as given; past dates and dates up to two years ahead (announced, not yet on sale) are fine."""
    if value is None:
        return None
    if value < LAUNCH_DATE_EARLIEST or value > today + LAUNCH_DATE_MAX_AHEAD:
        raise ValueError(f"launch date {value.isoformat()} must be between {LAUNCH_DATE_EARLIEST.year} and two years from today")
    return value


def clean_money(value, label: str) -> Decimal | None:
    """An amount of money such as a unit cost ("$4.20", "4,20", "1.200,50"), to the cent; blank = not given."""
    number = _number(value, label)
    return None if number is None else number.quantize(Decimal("0.01"))


def clean_count(value, label: str, minimum: int = 0) -> int | None:
    number = _number(value, label)
    if number is None:
        return None
    if number != number.to_integral_value():
        raise ValueError(f"{label} '{value}' must be a whole number")
    if number < minimum:
        raise ValueError(f"{label} '{value}' must be at least {minimum}")
    return int(number)


def clean_rate(value, label: str) -> float | None:
    number = _number(value, label)
    return None if number is None else float(number)


_LEAD_TIME = re.compile(r"^([0-9.]+)\s*(d|day|days|w|wk|wks|week|weeks)?$")


SUPPLIER_MAX = 120


def clean_supplier(value) -> str | None:
    """A supplier name as typed, spaces tidied; blank = not set. Too long is a mistake in the file, not a name."""
    text = " ".join(str(value or "").split())
    if len(text) > SUPPLIER_MAX:
        raise ValueError(f"supplier is longer than {SUPPLIER_MAX} characters")
    return text or None


def clean_lead_time_days(value) -> int | None:
    """"21", "21 days", "3 weeks" -> days."""
    text = ("" if value is None else str(value)).strip().lower()
    if not text:
        return None
    match = _LEAD_TIME.match(text.replace(",", ""))
    if not match:
        raise ValueError(f"lead time '{value}' not understood: use days (21) or weeks (3 weeks)")
    try:
        days = round(float(match.group(1)) * (7 if (match.group(2) or "d").startswith("w") else 1))
    except ValueError:  # "1.2.3"
        raise ValueError(f"lead time '{value}' not understood: use days (21) or weeks (3 weeks)") from None
    if days > LEAD_TIME_MAX_DAYS:
        raise ValueError(f"lead time '{value}' is more than {LEAD_TIME_MAX_DAYS} days")
    return days
