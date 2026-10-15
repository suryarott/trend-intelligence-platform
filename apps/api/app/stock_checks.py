"""Competitor stock: which competitor listings to look up for a followed product, and what counts as a seller running out.

Pure functions (no database, no network); the scheduling is app/tasks/stock_checks.py and the alert is raised with the other price events
(app/tasks/price_events.py). A Google Shopping search result has no stock status; the product's own page lists each seller with its
availability (DataForSEO product_info, "in_stock" for every seller in the 2026-10-14 probe).
"""

from __future__ import annotations

from app.price_events import money
from app.price_position import usable_offers

LISTINGS_PER_PRODUCT = 3  # the cheapest competitor listings of a reading are the ones whose stock matters to the client's price
REFRESH_DAYS = 6  # a listing is looked up again this long after its last lookup (about weekly, like the price readings)
_OUT = ("out_of_stock", "out of stock", "sold_out", "sold out", "unavailable", "discontinued")


def stock_listings(offers: list[dict], limit: int = LISTINGS_PER_PRODUCT) -> list[dict]:
    """The cheapest comparable offers with a listing id, one per listing: [{listing_id, title, price, currency, seller}]."""
    _, kept, _ = usable_offers(offers)
    out, seen = [], set()
    for offer in sorted(kept, key=lambda o: o["price"]):
        listing = offer.get("listing_id")
        if listing and listing not in seen:
            seen.add(listing)
            out.append({k: offer.get(k) for k in ("listing_id", "title", "price", "currency", "seller")})
        if len(out) == limit:
            break
    return out


def is_out(availability: str | None) -> bool:
    value = (availability or "").strip().lower()
    return any(word in value for word in _OUT)


def newly_out(previous: list[dict], latest: list[dict]) -> list[dict]:
    """Sellers of a listing that were in stock at the previous lookup and are out of stock now (a seller that is gone from the page is
    not counted: gone is not the same as out of stock)."""
    before = {s.get("name"): s for s in previous if s.get("name")}
    return [s for s in latest if s.get("name") in before and is_out(s.get("availability")) and not is_out(before[s["name"]].get("availability"))]


def event(listing_title: str | None, sellers: list[dict], checked_before: str) -> dict:
    """The competitor_out_of_stock price event for one listing (a statement of what was seen, never advice to change a price)."""
    names = ", ".join(s["name"] for s in sellers)
    price = next((s for s in sellers if isinstance(s.get("price"), (int, float))), None)
    at = f" (listed at {money(price['price'], price.get('currency'))})" if price else ""
    return {
        "kind": "competitor_out_of_stock",
        "headline": f"{names} {'is' if len(sellers) == 1 else 'are'} out of stock of “{listing_title or 'a competing listing'}”{at}; in stock on {checked_before}.",
        "details": {"sellers": [s["name"] for s in sellers], "listing_title": listing_title, "in_stock_on": checked_before},
    }
