"""eBay source adapter — the official eBay Browse API
(`item_summary/search`), authenticated via OAuth2 `client_credentials`
(app-only, no user login) — the same auth shape as reddit.py's Reddit
connector. Genuinely Tier 1 (docs/DATA_ACQUISITION_TIERS.md): eBay's own
sanctioned endpoint, not a vendor scraping the platform on our behalf.

2026-09-09: added alongside etsy.py to replace amazon.py (removed the
same day — omkarcloud's hosted, vendor-scraped Amazon API). Not the same
marketplace, deliberately: scraping Amazon directly ourselves would trade
one vendor-scraping risk for another (Amazon's own anti-bot is exactly
the class of protection this service dropped its anti-detect tier for,
see router.py's docstring), so this replaces the *role* Amazon played
(a real marketplace signal) with a different, fully sanctioned
marketplace instead of trying to keep Amazon specifically.

Feature-flagged off by default, same reasoning as every other real
connector here — turning this on means the operator has their own free
eBay Developer Program keys (developer.ebay.com, "App ID" and "Cert ID"
from a registered application — no approval wait like Reddit's or Google
Ads' developer tokens, this one's instant self-service).

Not yet live-tested against real keys (none exist in this development
environment) — the OAuth token endpoint, search endpoint, and response
shape (itemId, title, price.value/price.currency, itemWebUrl) follow
eBay's own published OpenAPI spec exactly (cross-checked against a
GitHub mirror of it after eBay's own docs site blocked automated
fetches); the first real run against real keys is the actual
verification, same "built against docs, not a sandbox" situation
reddit.py's own docstring describes.
"""

from __future__ import annotations

import asyncio

import httpx

from app.config import settings
from app.raw_archive import archive

TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
API_BASE = "https://api.ebay.com/buy/browse/v1"
OAUTH_SCOPE = "https://api.ebay.com/oauth/api_scope"
SOURCE_NAME = "ebay"

# Same seed terms as amazon.py used, kept deliberately — comparable
# category coverage across marketplace sources, not a claim of coverage
# (same reasoning google_trends.py's/keyword_planner.py's SEED_KEYWORDS
# already document).
SEED_SEARCH_TERMS: list[str] = [
    "running shoes",
    "recovery sandals",
    "skincare routine",
]
ITEMS_PER_TERM = 8
REQUEST_DELAY_SECONDS = 1.0


class EbayConnector:
    def __init__(self) -> None:
        if not settings.ebay_connector_enabled:
            raise RuntimeError(
                "eBay connector is disabled (ebay_connector_enabled=False) — "
                "requires your own eBay Developer Program keys, a deliberate operator decision, not a bug."
            )
        if not settings.ebay_client_id or not settings.ebay_client_secret:
            raise RuntimeError(
                "ebay_connector_enabled=True but ebay_client_id / ebay_client_secret are not set — "
                "register a free app at https://developer.ebay.com/my/keys before this can authenticate."
            )
        self._token: str | None = None

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        if self._token is not None:
            return self._token
        response = await client.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials", "scope": OAUTH_SCOPE},
            auth=(settings.ebay_client_id, settings.ebay_client_secret),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        response.raise_for_status()
        self._token = response.json()["access_token"]
        return self._token

    async def fetch_signals(self, terms: list[str] | None = None) -> tuple[list[dict], list[dict], list[str]]:
        """Returns (staged_raw_signals dicts, staged_products dicts, terms
        that failed) — same per-mention duality amazon.py's own
        fetch_signals used to document: each item found is both a
        catalog entry and a one-line mention."""
        terms = terms or SEED_SEARCH_TERMS
        signals: list[dict] = []
        products: list[dict] = []
        failed: list[str] = []

        async with httpx.AsyncClient(timeout=20.0) as client:
            token = await self._get_token(client)
            headers = {"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"}

            for i, term in enumerate(terms):
                if i > 0:
                    await asyncio.sleep(REQUEST_DELAY_SECONDS)
                try:
                    response = await client.get(
                        f"{API_BASE}/item_summary/search",
                        params={"q": term, "limit": ITEMS_PER_TERM},
                        headers=headers,
                    )
                    response.raise_for_status()
                    body = response.json()
                    await archive("api", SOURCE_NAME, body, term=term)
                    items = body.get("itemSummaries", [])
                except Exception:  # noqa: BLE001 — one term's failure isolated
                    failed.append(term)
                    continue

                for item in items:
                    product = _item_to_product(item, term)
                    if product is None:
                        continue
                    signals.append(_product_to_signal(product))
                    products.append(product)

        return signals, products, failed


def _item_to_product(item: dict, term: str) -> dict | None:
    item_id = item.get("itemId")
    title = item.get("title")
    if not item_id or not title:
        return None
    price = item.get("price") or {}
    return {
        "source": SOURCE_NAME,
        "external_id": item_id,
        "name": title,
        "description": None,  # item_summary/search is a listing search, not a full item fetch — no description here, same reasoning amazon.py's own /amazon/search-only scope documented
        "price": price.get("value"),
        "currency": price.get("currency"),
        "category": term,
        "product_url": item.get("itemWebUrl"),
        "image_url": (item.get("image") or {}).get("imageUrl"),
    }


def _product_to_signal(product: dict) -> dict:
    price_note = f" ({product['currency']} {product['price']})" if product.get("price") else ""
    return {
        "source": SOURCE_NAME,
        "external_id": product["external_id"],
        "raw_text": f"\"{product['name']}\" is listed on eBay for \"{product['category']}\"{price_note}.",
        # No sold-count/watcher number available from item_summary/search
        # — left null rather than invented, same reasoning as every other
        # source with no real volume number (RawSignal's own docstring).
        "engagement": None,
    }
