"""Amazon source adapter — via omkarcloud's hosted Amazon Scraper API
(https://github.com/omkarcloud/amazon-scraper), not a scrape this service
runs itself. A real marketplace signal (what's actually selling, at what
price, with how many reviews) that neither app/scraping/fetch.py nor
antibot.py has any real shot at reaching directly — Amazon's own bot
detection is well beyond what antibot.py's Botasaurus tier is calibrated
against (see that module's own docstring), and scraping Amazon directly
would be its own ToS call this connector avoids entirely by using their
sanctioned API instead.

Feature-flagged off by default, same reasoning as reddit.py/
google_trends.py — turning this on means the operator has their own
omkar.cloud API key (free signup, no card required) and has made their
own call about it.

Free tier is 200 requests/month (as of when this was written — see that
repo's own pricing table; a paid plan just means raising
AMAZON_SCRAPER_MONTHLY_QUOTA to match, no code change). That's tiny, so
this deliberately spends it on a small seed list and one `best_sellers`-
sorted search per term rather than open-ended querying — 3 terms/day is
~90 calls/month, leaving real headroom for ad-hoc manual runs. app/
quota.py enforces the actual cap so a bug here (or a shortened beat
schedule) can't silently blow through the whole month's free budget.

Not yet live-tested against a real API key (none exists in this
development environment) — the request/response shapes below follow that
repo's own published README examples exactly, but the first real run
against a real key is the actual verification, same as reddit.py's own
"built against docs, not a sandbox" situation.
"""

from __future__ import annotations

import asyncio

import httpx

from app.config import settings
from app.quota import try_reserve

API_BASE = "https://amazon-scraper-api.omkar.cloud"
SOURCE_NAME = "amazon"

# A small, deliberately narrow seed list (see module docstring on why) —
# not a claim of category coverage, same spirit as google_trends.py's
# SEED_KEYWORDS / reddit.py's SEED_SUBREDDITS.
SEED_SEARCH_TERMS: list[str] = [
    "wireless earbuds",
    "running shoes",
    "skincare routine",
]
PRODUCTS_PER_TERM = 8  # keep the top N of one search page's results, not the full page
REQUEST_DELAY_SECONDS = 1.0


class AmazonConnector:
    def __init__(self) -> None:
        if not settings.amazon_connector_enabled:
            raise RuntimeError(
                "Amazon connector is disabled (amazon_connector_enabled=False) — "
                "requires your own omkar.cloud API key, a deliberate operator decision, not a bug."
            )
        if not settings.amazon_scraper_api_key:
            raise RuntimeError(
                "amazon_connector_enabled=True but amazon_scraper_api_key is not set — "
                "get a free key at https://github.com/omkarcloud/amazon-scraper before this can call anything."
            )

    async def fetch_signals(self, terms: list[str] | None = None) -> tuple[list[dict], list[dict], list[str]]:
        """Returns (staged_raw_signals dicts, staged_products dicts,
        terms that failed or were skipped). Each result is simultaneously
        a structured catalog entry AND a one-line mention — the same
        duality app/scraping/run.py already applies to a scraped product-
        listing page (§12's per-mention model), because a real Amazon
        listing genuinely is both."""
        terms = terms or SEED_SEARCH_TERMS
        signals: list[dict] = []
        products: list[dict] = []
        failed: list[str] = []

        async with httpx.AsyncClient(
            base_url=API_BASE,
            headers={"API-Key": settings.amazon_scraper_api_key},
            timeout=20.0,
        ) as client:
            for i, term in enumerate(terms):
                if i > 0:
                    await asyncio.sleep(REQUEST_DELAY_SECONDS)

                if not await try_reserve(SOURCE_NAME, settings.amazon_scraper_monthly_quota):
                    # Budget exhausted for this calendar month — stop
                    # spending rather than fail the run (matches the
                    # skipped_disabled/skipped_no_llm degradability
                    # pattern used elsewhere in this service).
                    failed.append(f"{term} (monthly quota exhausted)")
                    break

                try:
                    response = await client.get(
                        "/amazon/search",
                        params={"query": term, "country_code": "US", "sort_by": "best_sellers"},
                    )
                    response.raise_for_status()
                    results = response.json().get("results", [])
                except Exception:  # noqa: BLE001 — one term's failure isolated
                    failed.append(term)
                    continue

                for item in results[:PRODUCTS_PER_TERM]:
                    product = _item_to_product(item, term)
                    if product is None:
                        continue
                    # _product_to_signal reads the review count before
                    # it's stripped — db.py's insert_products() INSERTs
                    # exactly the keys it's given, and staged_products has
                    # no column for it.
                    signals.append(_product_to_signal(product))
                    del product["_reviews"]
                    products.append(product)

        return signals, products, failed


def _item_to_product(item: dict, term: str) -> dict | None:
    asin = item.get("asin")
    title = item.get("title")
    if not asin or not title:
        return None  # a row missing its own identity/name isn't a usable product
    return {
        "source": SOURCE_NAME,
        "external_id": asin,
        "name": title,
        "description": None,  # /amazon/search is a listing page — full description lives on /amazon/product-details, not fetched here to keep this to one call per term
        "price": item.get("price"),
        "currency": item.get("currency"),
        "category": term,
        "product_url": item.get("link"),
        "image_url": item.get("image_url"),
        # Carried through to the signal below, not part of staged_products'
        # own schema — reviews is a genuine popularity number
        # /amazon/search already returns for free, unlike the
        # web-scraping path (run.py's _product_to_signal), which has no
        # such number and leaves engagement null rather than inventing one.
        "_reviews": item.get("reviews"),
    }


def _product_to_signal(product: dict) -> dict:
    price_note = f" ({product['currency']} {product['price']})" if product.get("price") else ""
    return {
        "source": SOURCE_NAME,
        "external_id": product["external_id"],
        "raw_text": f"\"{product['name']}\" is a best-seller in Amazon search results for \"{product['category']}\"{price_note}.",
        "engagement": product.get("_reviews"),
    }
