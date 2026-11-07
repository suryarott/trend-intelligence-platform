"""A thin client for Firecrawl Cloud's v2 REST API (https://api.firecrawl.dev): scrape one page.

Used only by the Flipkart collector, to try a page Flipkart refused once more (1 credit, FLIPKART_FIRECRAWL_FALLBACK). The competitor
store reads that used the rest of this client (map, AI extraction, credit checks, budgets) moved to the product scraper on 2026-11-06.
The proxy is always sent explicitly: Firecrawl's default ("auto") retries a blocked page through its dearer anti-bot proxy.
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
