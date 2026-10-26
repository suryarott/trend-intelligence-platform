"""A thin client for Firecrawl Cloud's v2 REST API (https://api.firecrawl.dev): scrape one page, map a site, read the credits left.

Firecrawl fetches from its own network, so a page it reads can never reach ours. Every call costs credits from the same monthly
plan (measured 2026-10-25, docs/FIRECRAWL_PROBE_2026-10-25.md: 1 per scrape, per map, per products.json page), so callers check the
budgets in app/quota.py before calling. The proxy is always sent explicitly: Firecrawl's default ("auto") retries a blocked page
through its dearer anti-bot proxy, which only a domain an admin allowed (allow_stealth) may use.

Pages are read one at a time with /v2/scrape, not with batch scrape: a batch answer carries no per-page fetch time, so it cannot show
that one site's pages were 2 s apart (rule 3). A scrape answers in 2 to 16 s, a bounded call, not a long-running job.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.config import MARKET, settings

API = "https://api.firecrawl.dev/v2"
MAX_AGE_MS = 6 * 24 * 3600 * 1000  # a copy Firecrawl fetched in the last 6 days is good enough (a refresh is weekly)


class FirecrawlError(RuntimeError):
    """The API itself refused (no credits, bad key, rate limit): the run stops, unlike a page that is blocked."""


@dataclass
class Page:
    status: int | None  # the site's HTTP status
    final_url: str | None  # where the page ended up after redirects
    html: str
    credits: int  # what Firecrawl charged for this call
    proxy_used: str | None
    error: str | None = None
    json: dict | None = None  # the AI extraction's answer (extract_product), None for a plain scrape


def _headers() -> dict:
    return {"Authorization": f"Bearer {settings.firecrawl_api_key}"}


def _check(response: httpx.Response) -> dict:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code in (401, 402, 403, 429) or response.status_code >= 500:
        raise FirecrawlError(f"Firecrawl {response.status_code}: {str(body.get('error') or response.text)[:200]}")
    return body


async def scrape(client: httpx.AsyncClient, url: str, stealth: bool = False) -> Page:
    """One page's raw HTML. `stealth` lets Firecrawl retry a blocked page through its anti-bot proxy (only for allow_stealth domains)."""
    response = await client.post(f"{API}/scrape", headers=_headers(), timeout=settings.firecrawl_timeout_seconds + 15, json={
        "url": url, "formats": ["rawHtml"], "onlyMainContent": False, "blockAds": True, "proxy": "auto" if stealth else "basic",
        "maxAge": MAX_AGE_MS, "timeout": settings.firecrawl_timeout_seconds * 1000, "location": {"country": MARKET.google_geo},
    })
    body = _check(response)
    data = body.get("data") or {}
    meta = data.get("metadata") or {}
    return Page(status=meta.get("statusCode"), final_url=meta.get("url") or meta.get("sourceURL"), html=data.get("rawHtml") or "",
                credits=int(meta.get("creditsUsed") or (1 if body.get("success") else 0)), proxy_used=meta.get("proxyUsed"),
                error=None if body.get("success") else str(body.get("error") or "failed")[:200])


PRODUCT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"}, "brand": {"type": "string"}, "sku": {"type": "string"},
        "price": {"type": "number", "description": "the current selling price of the main product, without currency symbol"},
        "currency": {"type": "string", "description": "ISO 4217 code, e.g. USD"},
        "availability": {"type": "string", "enum": ["in_stock", "out_of_stock", "preorder", "unknown"]},
    },
    "required": ["name", "price"],
}


async def extract_product(client: httpx.AsyncClient, url: str, stealth: bool = False) -> Page:
    """One product page read by Firecrawl's AI extraction (the JSON format: 5 credits a page by its billing page, measured in creditsUsed),
    for a store whose pages carry no JSON-LD or OpenGraph price. Only short facts come back, never the page."""
    response = await client.post(f"{API}/scrape", headers=_headers(), timeout=settings.firecrawl_timeout_seconds + 30, json={
        "url": url, "formats": [{"type": "json", "schema": PRODUCT_SCHEMA,
                                 "prompt": "The main product on this page: its name, brand, SKU, current price, currency and stock. Leave out anything not on the page."}],
        "onlyMainContent": True, "blockAds": True, "proxy": "auto" if stealth else "basic", "maxAge": MAX_AGE_MS,
        "timeout": settings.firecrawl_timeout_seconds * 1000, "location": {"country": MARKET.google_geo},
    })
    body = _check(response)
    data = body.get("data") or {}
    meta = data.get("metadata") or {}
    return Page(status=meta.get("statusCode"), final_url=meta.get("url") or meta.get("sourceURL"), html="",
                credits=int(meta.get("creditsUsed") or (settings.firecrawl_llm_credits_per_page if body.get("success") else 0)),
                proxy_used=meta.get("proxyUsed"), error=None if body.get("success") else str(body.get("error") or "failed")[:200],
                json=data.get("json") if isinstance(data.get("json"), dict) else None)


async def map_site(client: httpx.AsyncClient, url: str, limit: int = 5000) -> list[str]:
    """The links Firecrawl knows for a site (sitemap and crawl index). 1 credit (measured); the answer carries no creditsUsed."""
    response = await client.post(f"{API}/map", headers=_headers(), timeout=120, json={
        "url": url, "limit": limit, "includeSubdomains": False, "location": {"country": MARKET.google_geo},
    })
    body = _check(response)
    return [x["url"] if isinstance(x, dict) else x for x in body.get("links") or []]


async def credits_left(client: httpx.AsyncClient) -> int:
    """The account's remaining credits (free to call). Catches spend that the Redis budgets did not see."""
    body = _check(await client.get(f"{API}/team/credit-usage", headers=_headers(), timeout=30))
    return int((body.get("data") or {}).get("remainingCredits") or 0)
