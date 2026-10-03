"""Validation shared by the manual product form and the catalog CSV
import, so both paths accept exactly the same values."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from app.llm import CATEGORY_TAXONOMY

MAX_SKU_LENGTH = 100
MAX_URL_LENGTH = 2000


def clean_sku(value: str | None) -> str | None:
    sku = (value or "").strip()
    if not sku:
        return None
    if len(sku) > MAX_SKU_LENGTH:
        raise ValueError(f"SKU longer than {MAX_SKU_LENGTH} characters")
    return sku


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


def _number(value, label: str) -> Decimal | None:
    text = re.sub(r"[,\s$\u20ac\u00a3]", "", "" if value is None else str(value))
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{label} '{value}' is not a number") from None
    if not number.is_finite() or number < 0:
        raise ValueError(f"{label} '{value}' must be zero or more")
    return number


def clean_price(value) -> Decimal | None:
    number = _number(value, "price")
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


def clean_lead_time_days(value) -> int | None:
    """"21", "21 days", "3 weeks" -> days."""
    text = ("" if value is None else str(value)).strip().lower()
    if not text:
        return None
    match = _LEAD_TIME.match(text.replace(",", ""))
    if not match:
        raise ValueError(f"lead time '{value}' not understood: use days (21) or weeks (3 weeks)")
    days = float(match.group(1)) * (7 if (match.group(2) or "d").startswith("w") else 1)
    return round(days)
