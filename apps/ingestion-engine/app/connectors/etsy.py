"""Etsy source adapter — the official Etsy Open API v3
(`GET /v3/application/listings/active`), authenticated with a plain API
key header (`x-api-key`) — simpler than OAuth2, since this is public,
read-only listing search with no user-scoped data involved. Genuinely
Tier 1 (docs/DATA_ACQUISITION_TIERS.md): Etsy's own sanctioned endpoint,
not a vendor scraping the platform on our behalf.

2026-09-09: added alongside ebay.py to replace amazon.py (removed the
same day — see ebay.py's own docstring for the full reasoning; this
picks Etsy specifically because its maker/consumer-goods marketplace is
a closer category match to this platform's product-trend focus than a
generic marketplace would be).

Feature-flagged off by default, same reasoning as every other real
connector here — turning this on means the operator has their own free
Etsy Open API key (a "keystring," from etsy.com/developers/your-apps —
instant self-service, no approval wait).

Free tier is a real, published number: 10,000 requests/24h (a rolling
window, not a fixed midnight reset) and 10 requests/second, per API key
— etsy_daily_quota (config.py) defaults to that exact published number;
app/quota.py enforces it with period="day" the same way youtube.py's
daily budget works, even though this connector's own real usage (a
handful of calls/day) is nowhere close to it.

2026-09-11: live-verified against a real key, and two things built
against the docs alone turned out wrong — this is exactly why "first
real run is the actual verification" is a real step, not a formality:
  - `x-api-key` needs the keystring *and* the shared secret, colon-
    joined (`keystring:secret`) — a keystring-only header gets a real
    403 "Shared secret is required in x-api-key header." Etsy's own
    docs (a ping-endpoint example using the keystring alone) implied
    otherwise; the real search endpoint disagreed.
  - The response actually includes a full `description` and a real
    `url` per listing — both wrongly assumed absent (description was
    assumed to need a separate per-listing fetch; url was constructed
    manually instead of read). Fixed below to use the real fields.
The `{count, results}` envelope and the price object's `{amount,
divisor, currency_code}` shape were both correct as originally built.
"""

from __future__ import annotations

import asyncio

import httpx

from app.config import settings
from app.raw_archive import archive
from app.quota import try_reserve

API_BASE = "https://openapi.etsy.com/v3/application"
SOURCE_NAME = "etsy"

# Same seed terms as amazon.py/ebay.py used, kept deliberately —
# comparable category coverage across marketplace sources, not a claim
# of coverage (same reasoning google_trends.py's SEED_KEYWORDS already
# documents).
SEED_SEARCH_TERMS: list[str] = [
    "running shoes",
    "recovery sandals",
    "skincare routine",
]
LISTINGS_PER_TERM = 8
REQUEST_DELAY_SECONDS = 1.0


class EtsyConnector:
    def __init__(self) -> None:
        if not settings.etsy_connector_enabled:
            raise RuntimeError(
                "Etsy connector is disabled (etsy_connector_enabled=False) — "
                "requires your own Etsy Open API key, a deliberate operator decision, not a bug."
            )
        if not settings.etsy_api_key or not settings.etsy_api_secret:
            raise RuntimeError(
                "etsy_connector_enabled=True but etsy_api_key and/or etsy_api_secret is not set — "
                "get a free key at https://www.etsy.com/developers/your-apps before this can call anything "
                "(both the keystring and the shared secret shown on the same app page are required)."
            )

    async def fetch_signals(self, terms: list[str] | None = None) -> tuple[list[dict], list[dict], list[str]]:
        """Returns (staged_raw_signals dicts, staged_products dicts, terms
        that failed or were skipped) — same per-mention duality
        amazon.py's own fetch_signals used to document."""
        terms = terms or SEED_SEARCH_TERMS
        signals: list[dict] = []
        products: list[dict] = []
        failed: list[str] = []

        # Colon-joined keystring:secret — see module docstring on why this
        # isn't just the keystring alone.
        api_key_header = f"{settings.etsy_api_key}:{settings.etsy_api_secret}"
        async with httpx.AsyncClient(base_url=API_BASE, headers={"x-api-key": api_key_header}, timeout=20.0) as client:
            for i, term in enumerate(terms):
                if i > 0:
                    await asyncio.sleep(REQUEST_DELAY_SECONDS)

                if not await try_reserve(SOURCE_NAME, settings.etsy_daily_quota, period="day"):
                    failed.append(f"{term} (daily quota exhausted)")
                    break

                try:
                    response = await client.get(
                        "/listings/active",
                        params={"keywords": term, "limit": LISTINGS_PER_TERM},
                    )
                    response.raise_for_status()
                    body = response.json()
                    await archive("api", SOURCE_NAME, body, term=term)
                    results = body.get("results", [])
                except Exception:  # noqa: BLE001 — one term's failure isolated
                    failed.append(term)
                    continue

                for item in results:
                    product = _listing_to_product(item, term)
                    if product is None:
                        continue
                    signals.append(_product_to_signal(product))
                    products.append(product)

        return signals, products, failed


_DESCRIPTION_CHARS = 1000  # some real listings run to several paragraphs — a catalog field, not a signal snippet, but still not worth storing unbounded


def _listing_to_product(item: dict, term: str) -> dict | None:
    listing_id = item.get("listing_id")
    title = item.get("title")
    if not listing_id or not title:
        return None
    price = item.get("price") or {}
    amount = price.get("amount")
    divisor = price.get("divisor")
    real_price = (amount / divisor) if amount is not None and divisor else None
    description = (item.get("description") or "").strip()[:_DESCRIPTION_CHARS] or None
    return {
        "source": SOURCE_NAME,
        "external_id": str(listing_id),
        "name": title,
        "description": description,
        "price": real_price,
        "currency": price.get("currency_code"),
        "category": term,
        # The listing search response includes its own real url (a
        # human-readable SEO slug appended to the bare listing path) —
        # preferred over constructing one, with the bare-path fallback
        # kept only for the unlikely case a result is missing it.
        "product_url": item.get("url") or f"https://www.etsy.com/listing/{listing_id}",
        "image_url": None,  # not requested in this search (would need includes=Images, an extra param not used here to keep this to the plain listing-search shape)
    }


def _product_to_signal(product: dict) -> dict:
    price_note = f" ({product['currency']} {product['price']:.2f})" if product.get("price") else ""
    return {
        "source": SOURCE_NAME,
        "external_id": product["external_id"],
        "raw_text": f"\"{product['name']}\" is listed on Etsy for \"{product['category']}\"{price_note}.",
        # No favorite/sold-count number available from this search
        # endpoint — left null rather than invented, same reasoning as
        # every other source with no real volume number (RawSignal's own
        # docstring).
        "engagement": None,
    }
