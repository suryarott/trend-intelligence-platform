"""Walmart and Target through Apify actors: for the sites whose products are drawn by JavaScript, which a plain fetch cannot read (and which
block datacenter addresses even for a browser). Paid per product, so this is walled in:

- the actors are fixed here, never named by a caller; an address must be on the source's own site;
- each run has a charge cap (Apify's `maxTotalChargeUsd`), each job a spending limit, and no run starts when Apify's monthly usage is within
  a reserve of the account's limit (the same stop the ingestion engine uses);
- the cost of each item is worked out from the products returned and the actor's listed price (a pay-per-event run reports 0 in
  `usageTotalUsd`), and added up per job. It is an estimate at the highest listed tier, so the real bill is at most this.

Actors chosen 2026-10-13 from the Apify store after a probe of each on the owner's own addresses (about 5 cents in all):
- Walmart: automation-lab/walmart-scraper. Takes search words and product pages. Walmart's category pages (/shop/...) returned nothing from
  the one other actor that claims them (epctex/walmart-scraper), so they are refused with a message instead.
- Target: automly/target-com-scraper. Takes search, category and product pages.
"""

from __future__ import annotations

import asyncio
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from app.config import settings
from app.extract import _clean

TERMINAL = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}
POLL_GRACE_SECONDS = 30  # how long past the run's own timeout we keep asking before we stop it ourselves
_limits: tuple[float, float, float] | None = None  # (when read, usage this month in USD, the account's monthly limit)


class Refused(Exception):
    """An item that was not run: a wrong address, a spending limit, no budget. Costs nothing."""

    cost = 0.0


class RunFailed(Exception):
    """A run that did not give products. `cost` is what the start of it is estimated to have cost."""

    def __init__(self, message: str, cost: float = 0.0) -> None:
        super().__init__(message)
        self.cost = cost


@dataclass(frozen=True)
class Source:
    label: str
    actor: str
    hosts: tuple[str, ...]
    item_usd: float  # per product, at the highest listed tier
    run_usd: float  # per run: the start event and what the platform charges for a run
    build: Callable[[str | None, str | None, int], dict]
    row: Callable[[dict], dict | None]

    def worst_case(self, products: int) -> float:
        return self.run_usd + products * self.item_usd


def _host_ok(url: str, hosts: tuple[str, ...]) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    return any(host == h or host.endswith("." + h) for h in hosts)


def _text(value: Any) -> str | None:
    if value is None or value == "" or isinstance(value, dict):
        return None
    if isinstance(value, bool) or (isinstance(value, str) and value.lower() in ("true", "false")):
        return "yes" if str(value).lower() == "true" else "no"
    if isinstance(value, (list, tuple)):
        return "; ".join(t for t in (_text(v) for v in value[:5]) if t) or None
    return _clean(value) or None


def _columns(item: dict, mapping: dict[str, str]) -> dict:
    return {column: _text(item.get(key)) for column, key in mapping.items()}


# --- Walmart -----------------------------------------------------------------------------------------------------------------------------

_WALMART = {"id": "usItemId", "name": "name", "brand": "brand", "price": "priceString", "was_price": "wasPrice", "savings": "savings", "on_sale": "onSale",
            "rating": "rating", "reviews": "reviewCount", "seller": "seller", "flag": "flag", "in_stock": "inStock", "sponsored": "isSponsored",
            "image": "thumbnail", "product_url": "url"}


def _walmart_input(keyword: str | None, url: str | None, products: int) -> dict:
    if keyword:
        return {"searchQueries": [keyword], "maxProductsPerSearch": products, "maxSearchPages": 1}
    if not _host_ok(url or "", ("walmart.com",)):
        raise Refused("This is not a Walmart address.")
    parts = urllib.parse.urlsplit(url)
    if parts.path.startswith("/search"):
        query = urllib.parse.parse_qs(parts.query)
        words = ((query.get("q") or query.get("query") or [""])[0]).strip()
        if not words:
            raise Refused("This Walmart search address has no search words (q=...).")
        return {"searchQueries": [words], "maxProductsPerSearch": products, "maxSearchPages": 1}
    if parts.path.startswith("/ip/"):
        return {"productUrls": [url]}
    raise Refused("Walmart category pages (walmart.com/shop/...) are not supported: use keywords, a search address (walmart.com/search?q=...) or a product page (walmart.com/ip/...).")


def _walmart_row(item: dict) -> dict | None:
    return _columns(item, _WALMART) if item.get("name") else None


# --- Target ------------------------------------------------------------------------------------------------------------------------------

_TARGET = {"id": "tcin", "title": "title", "brand": "brand", "price": "formattedPrice", "regular_price": "regularPrice", "on_sale": "isOnSale",
           "availability": "availability", "rating": "rating", "reviews": "reviewCount", "badges": "badges", "seller": "seller", "image": "image",
           "product_url": "url"}


def _target_input(keyword: str | None, url: str | None, products: int) -> dict:
    if keyword:
        return {"searchTerms": [keyword], "maxItems": products}
    if not _host_ok(url or "", ("target.com",)):
        raise Refused("This is not a Target address.")
    path = urllib.parse.urlsplit(url).path
    if path.startswith("/p/"):
        return {"startUrls": [{"url": url}], "maxItems": 1}
    if path.startswith(("/s", "/c/")):
        return {"startUrls": [{"url": url}], "maxItems": products}
    raise Refused("Give a Target search address (target.com/s?searchTerm=...), a category (target.com/c/...), a product page (target.com/p/...) or keywords.")


def _target_row(item: dict) -> dict | None:
    if item.get("type") not in (None, "product") or not item.get("title"):
        return None
    return _columns({**item, "image": (item.get("images") or [None])[0]}, _TARGET)


SOURCES: dict[str, Source] = {
    "walmart": Source("Walmart", "automation-lab/walmart-scraper", ("walmart.com",), item_usd=0.0046, run_usd=0.001, build=_walmart_input, row=_walmart_row),
    "target": Source("Target", "automly/target-com-scraper", ("target.com",), item_usd=0.00155, run_usd=0.01, build=_target_input, row=_target_row),
}


# --- the run -----------------------------------------------------------------------------------------------------------------------------


def _http(method: str, path: str, body: Any = None, timeout: float = 60) -> Any:
    request = urllib.request.Request(
        settings.apify_base_url + path, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {settings.apify_token}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — a fixed https address from settings
            return json.load(response)
    except urllib.error.HTTPError as exc:
        raise RunFailed(f"Apify answered {exc.code}") from None  # never the body or the address: they could carry the token
    except (urllib.error.URLError, OSError, ValueError):
        raise RunFailed("Apify could not be reached") from None


async def _call(method: str, path: str, body: Any = None) -> Any:
    return await asyncio.to_thread(_http, method, path, body)


async def _check_budget(worst_case: float) -> None:
    """Refuses when this run could take the month past the account's limit, less the reserve. Usage is read at most once a minute and
    counted up with what this service itself spends in between."""
    global _limits
    if _limits is None or time.monotonic() - _limits[0] > 60:
        data = (await _call("GET", "/users/me/limits"))["data"]
        _limits = (time.monotonic(), float(data["current"]["monthlyUsageUsd"]), float(data["limits"]["maxMonthlyUsageUsd"]))
    _, used, limit = _limits
    if used + worst_case + settings.apify_budget_reserve_usd > limit:
        raise Refused(f"Apify's monthly budget is nearly used up (${used:.2f} of ${limit:.2f}), so this item was not run.")


@dataclass
class Result:
    items: list[dict]
    cost: float


async def run(source: Source, payload: dict, products: int) -> Result:
    """One actor run for one keyword or address; the products it returned and what it is estimated to have cost."""
    global _limits
    worst = source.worst_case(products)
    await _check_budget(worst)
    query = urllib.parse.urlencode({"maxTotalChargeUsd": round(max(0.02, worst * 1.5), 4), "timeout": settings.apify_timeout_seconds})
    started = (await _call("POST", f"/acts/{source.actor.replace('/', '~')}/runs?{query}", payload))["data"]
    deadline = time.monotonic() + settings.apify_timeout_seconds + POLL_GRACE_SECONDS
    current = started
    while current["status"] not in TERMINAL:
        if time.monotonic() > deadline:
            try:
                await _call("POST", f"/actor-runs/{started['id']}/abort")
            except RunFailed:
                pass
            raise RunFailed(f"{source.label} took too long, so the run was stopped.", source.run_usd)
        current = (await _call("GET", f"/actor-runs/{started['id']}?waitForFinish=20"))["data"]
    if current["status"] != "SUCCEEDED":
        raise RunFailed(f"The {source.label} run ended as {current['status'].lower()}.", source.run_usd)
    items = await _call("GET", f"/datasets/{current['defaultDatasetId']}/items?clean=true&limit={products}")
    items = [i for i in items if isinstance(i, dict)][:products]
    cost = source.run_usd + len(items) * source.item_usd
    if _limits is not None:
        _limits = (_limits[0], _limits[1] + cost, _limits[2])
    return Result(items, cost)
