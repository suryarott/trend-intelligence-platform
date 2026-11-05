"""Manual marketplace uploads: the universal listing-snapshot CSV (docs/INDIA_RELEASE_PLAN.md, version 1) checked row by row.

For marketplaces our collectors cannot read (Meesho, Ajio, TataCliq, quick commerce), an admin captures listing pages and uploads them. Every row is
checked: a bad row is reported with its line number and left out, the good rows are kept, so one typo does not reject a whole capture. A file missing
a required column is refused whole. Short facts only: titles cut at 300 characters, nothing like review text is accepted (there is no column for it).
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

REQUIRED = ("marketplace", "country", "captured_on", "page_type", "query", "rank", "product_id", "title", "price", "currency", "url")
OPTIONAL = ("city", "pincode", "brand", "mrp", "rating", "rating_count", "in_stock", "badges", "seller", "image_url")
COUNTRIES = {"US", "IN", "CA"}
PAGE_TYPES = {"search", "category", "bestseller", "new_arrivals"}
MAX_ROWS = 50_000
MAX_ERRORS = 50
OLDEST_DAYS = 400
_MARKETPLACE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,39}$")
_YES, _NO = {"yes", "y", "true", "1", "in stock", "in_stock"}, {"no", "n", "false", "0", "out of stock", "out_of_stock"}

TEMPLATE = ",".join(REQUIRED + OPTIONAL) + "\n" + ",".join([
    "meesho", "IN", "2026-10-27", "search", "kurti for women", "1", "4f8kq2", "Rayon Printed Straight Kurti", "289", "INR",
    "https://www.meesho.com/rayon-printed-straight-kurti/p/4f8kq2", "", "", "", "999", "4.1", "12450", "yes", "Free Delivery;Bestseller", "", "",
]) + "\n"


class MissingColumns(ValueError):
    pass


def _money(raw: str) -> Decimal | None:
    text = re.sub(r"[₹$,\s]|Rs\.?|INR|USD|CAD", "", raw or "", flags=re.I)
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"not a number: {raw!r}") from None
    if value < 0 or value >= Decimal("10000000000"):
        raise ValueError(f"out of range: {raw!r}")
    return value.quantize(Decimal("0.01"))


def _int(raw: str, name: str) -> int | None:
    text = (raw or "").replace(",", "").strip()
    if not text:
        return None
    if not text.isdigit():
        raise ValueError(f"{name} is not a whole number: {raw!r}")
    return int(text)


def _url(raw: str, name: str, required: bool) -> str | None:
    text = (raw or "").strip()
    if not text:
        if required:
            raise ValueError(f"{name} is empty")
        return None
    if urlsplit(text).scheme not in ("http", "https") or not urlsplit(text).netloc:
        raise ValueError(f"{name} is not an http(s) link: {text[:60]!r}")
    return text[:2000]


def _row(raw: dict, today: date) -> dict:
    get = lambda k: (raw.get(k) or "").strip()  # noqa: E731
    marketplace = get("marketplace").lower()
    if not _MARKETPLACE.match(marketplace):
        raise ValueError(f"marketplace must be a short lower-case name like meesho: {get('marketplace')!r}")
    country = get("country").upper()
    if country not in COUNTRIES:
        raise ValueError(f"country must be one of {', '.join(sorted(COUNTRIES))}: {get('country')!r}")
    try:
        captured_on = date.fromisoformat(get("captured_on"))
    except ValueError:
        raise ValueError(f"captured_on must be a date like 2026-10-27: {get('captured_on')!r}") from None
    if captured_on > today or captured_on < today - timedelta(days=OLDEST_DAYS):
        raise ValueError(f"captured_on is in the future or more than {OLDEST_DAYS} days old: {captured_on}")
    page_type = get("page_type").lower()
    if page_type not in PAGE_TYPES:
        raise ValueError(f"page_type must be one of {', '.join(sorted(PAGE_TYPES))}: {get('page_type')!r}")
    query = " ".join(get("query").split())[:200]
    if not query:
        raise ValueError("query is empty")
    rank = _int(get("rank"), "rank")
    if not rank:
        raise ValueError("rank must be 1 or more")
    product_id = get("product_id")[:120]
    title = " ".join(get("title").split())[:300]
    if not product_id or not title:
        raise ValueError("product_id and title are required")
    price = _money(get("price"))
    if price is None:
        raise ValueError("price is empty")
    currency = get("currency").upper()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError(f"currency must be a 3-letter code like INR: {get('currency')!r}")
    rating = _money(get("rating"))
    if rating is not None and rating > 5:
        raise ValueError(f"rating must be 0 to 5: {get('rating')!r}")
    stock = get("in_stock").lower()
    if stock and stock not in _YES | _NO:
        raise ValueError(f"in_stock must be yes or no: {get('in_stock')!r}")
    return {
        "marketplace": marketplace, "country": country, "captured_on": captured_on, "page_type": page_type, "query": query,
        "city": get("city")[:80], "pincode": get("pincode")[:12] or None, "rank": rank, "product_id": product_id, "title": title,
        "brand": get("brand")[:120] or None, "price": price, "mrp": _money(get("mrp")), "currency": currency,
        "rating": rating.quantize(Decimal("0.1")) if rating is not None else None, "rating_count": _int(get("rating_count"), "rating_count"),
        "in_stock": None if not stock else stock in _YES,
        "badges": [b.strip()[:60] for b in get("badges").split(";") if b.strip()][:10],
        "seller": get("seller")[:120] or None, "url": _url(get("url"), "url", True), "image_url": _url(get("image_url"), "image_url", False),
        "source": "upload",
    }


def parse_listings(text: str, today: date | None = None) -> tuple[list[dict], dict]:
    """(good rows, report {read, rejected, duplicates, errors: [{line, message}] (at most MAX_ERRORS listed)}). Raises MissingColumns when a
    required column is absent. A row repeating an earlier row's capture key counts as a duplicate and is left out."""
    today = today or date.today()
    reader = csv.DictReader(io.StringIO(text))
    headers = {(h or "").strip().lower() for h in reader.fieldnames or []}
    missing = [c for c in REQUIRED if c not in headers]
    if missing:
        raise MissingColumns(f"missing required columns: {', '.join(missing)}")
    rows, errors, keys, read, rejected, duplicates = [], [], set(), 0, 0, 0
    for line, raw in enumerate(reader, start=2):
        read += 1
        if read > MAX_ROWS:
            errors.append({"line": line, "message": f"more than {MAX_ROWS:,} rows: the rest of the file was not read"})
            break
        raw = {(k or "").strip().lower(): v for k, v in raw.items()}
        try:
            row = _row(raw, today)
        except ValueError as exc:
            rejected += 1
            if len(errors) < MAX_ERRORS:
                errors.append({"line": line, "message": str(exc)})
            continue
        key = (row["marketplace"], row["country"], row["captured_on"], row["page_type"], row["query"], row["city"], row["product_id"])
        if key in keys:
            duplicates += 1
            continue
        keys.add(key)
        rows.append(row)
    return rows, {"read": min(read, MAX_ROWS), "rejected": rejected, "duplicates": duplicates, "errors": errors}
