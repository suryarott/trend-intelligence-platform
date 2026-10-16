"""DataForSEO Merchant API — Google Shopping product search and product
details, used to enrich a client's catalog with pictures, specifications
and market prices (app/tasks/product_enrichment.py).

Verified against DataForSEO's docs and a live call on 2026-09-27 (not
guessed):
- Task-based: POST .../task_post (up to 100 tasks per call), then GET
  .../task_get/advanced/{id}. status_code 20000 = ready; 40601/40602 =
  still queued/in progress. Google Shopping has no live mode.
- products: `keyword` + location + language (+ priority, depth). Items of
  type google_shopping_serp carry title, price, currency, seller,
  product_rating, product_images, and three ids (product_id, data_docid,
  gid). Carousel items nest the same fields under `items`.
- product_info: one of product_id / data_docid / gid + location +
  language. (The old product_spec endpoint is retired; its data moved
  here.) One item of type product_info_element with title, description,
  url, images, features, specifications
  [{specification_name, specification_value, block_name}], sellers
  [{title, url, price{current,...}, seller_rating, product_availability}],
  variations, rating.
- Cost seen live: $0.002 per task at priority 2 (~1 minute); priority 1 is
  half that but can take up to ~45 minutes.
- Spec names arrive HTML-escaped ("Men&#39;s Size") — unescaped here.
"""

from __future__ import annotations

import html
from dataclasses import dataclass

import httpx

from app.config import settings
from app.raw_archive import archive

API_BASE = "https://api.dataforseo.com/v3/merchant/google"
READY = 20000
TASK_CREATED = 20100
PENDING = {40601, 40602}  # "Task Handed" / "Task In Queue"
MAX_CANDIDATES = 6
NEGATIVE_SPEC_VALUES = {"no", "n/a", "none"}


class MerchantNotConfiguredError(RuntimeError):
    pass


class MerchantAPIError(RuntimeError):
    pass


@dataclass
class PostedTask:
    task_id: str
    cost_usd: float


@dataclass
class TaskResult:
    state: str  # "pending" | "done" | "error"
    result: dict | None = None
    message: str | None = None


def _clean(text) -> str | None:
    if text is None:
        return None
    value = html.unescape(str(text)).strip()
    return value or None


class MerchantAPI:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise MerchantNotConfiguredError(
                "DataForSEO isn't configured on this deployment (DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD)."
            )
        self._client = client
        self._auth = (settings.dataforseo_login, settings.dataforseo_password)

    async def _request(self, method: str, url: str, **kwargs) -> dict:
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=60.0)
        try:
            response = await client.request(method, url, auth=self._auth, **kwargs)
        finally:
            if owns:
                await client.aclose()
        if response.status_code >= 400:
            await archive("api", "dataforseo_merchant_error", {"url": url, "http_status": response.status_code, "text": response.text[:2000]}, status="failed")
            raise MerchantAPIError(f"DataForSEO HTTP {response.status_code}: {response.text[:300]}")
        body = response.json()
        if body.get("status_code") != READY:
            await archive("api", "dataforseo_merchant_error", {"url": url, "response": body}, status="failed")
            raise MerchantAPIError(f"DataForSEO {body.get('status_code')}: {body.get('status_message')}")
        return body

    def _location(self) -> dict:
        return {
            "location_code": settings.dataforseo_merchant_location_code,
            "language_code": settings.dataforseo_merchant_language_code,
            "priority": settings.dataforseo_merchant_priority,
        }

    async def _post(self, kind: str, payload: dict, location: dict | None = None) -> PostedTask:
        request = {**payload, **(location or self._location())}
        body = await self._request("POST", f"{API_BASE}/{kind}/task_post", json=[request])
        # The posted task is the paid step: its id and cost are the receipt for the result saved by get_task.
        await archive("api", f"dataforseo_merchant_{kind}_post", body, request=request)
        task = body["tasks"][0]
        if task.get("status_code") != TASK_CREATED:
            raise MerchantAPIError(f"DataForSEO task rejected ({task.get('status_code')}): {task.get('status_message')}")
        return PostedTask(task_id=task["id"], cost_usd=float(task.get("cost") or 0))

    async def search_products(self, keyword: str) -> PostedTask:
        return await self._post("products", {"keyword": keyword[:700], "depth": 20})

    async def search_offers(self, keyword: str, location_code: int, language_code: str) -> PostedTask:
        """The same Google Shopping search as search_products, in a chosen market (competitor
        pricing): ~50 priced offers with seller names come back, see parse_search_offers."""
        location = {**self._location(), "location_code": location_code, "language_code": language_code}
        return await self._post("products", {"keyword": keyword[:700], "depth": 20}, location)

    async def product_info(self, listing_id: str, location_code: int | None = None, language_code: str | None = None) -> PostedTask:
        """A listing's own page; in a chosen market when given (competitor stock checks), else the default one (catalogue enrichment)."""
        location = {**self._location(), "location_code": location_code, "language_code": language_code} if location_code else None
        return await self._post("product_info", {"product_id": listing_id}, location)

    async def get_task(self, kind: str, task_id: str) -> TaskResult:
        body = await self._request("GET", f"{API_BASE}/{kind}/task_get/advanced/{task_id}")
        task = body["tasks"][0]
        code = task.get("status_code")
        if code in PENDING:
            return TaskResult("pending")
        if code != READY:
            await archive("api", f"dataforseo_merchant_{kind}", body, task_id=task_id, status="failed")
            return TaskResult("error", message=f"{code}: {task.get('status_message')}")
        await archive("api", f"dataforseo_merchant_{kind}", body, task_id=task_id)
        return TaskResult("done", result=(task.get("result") or [None])[0] or {})


# --- parsing ------------------------------------------------------------------


def _rating(obj) -> dict | None:
    if not isinstance(obj, dict) or obj.get("value") is None:
        return None
    return {"value": obj.get("value"), "votes": obj.get("votes_count"), "max": obj.get("rating_max")}


def _candidate(item: dict) -> dict | None:
    listing_id = item.get("product_id")
    title = _clean(item.get("title"))
    if not listing_id or not title:
        return None
    images = [u for u in (item.get("product_images") or []) if isinstance(u, str) and u.startswith("https://")]
    return {
        "listing_id": str(listing_id),
        "title": title,
        "price": item.get("price"),
        "currency": item.get("currency"),
        "seller": _clean(item.get("seller")),
        "rating": _rating(item.get("product_rating")),
        "image_url": images[0] if images else None,
        "shopping_url": item.get("shopping_url"),
    }


def parse_candidates(result: dict) -> list[dict]:
    """Top distinct listings from a products search, in Google's order —
    organic results plus anything inside carousels; ads (which carry no
    product ids or prices) are skipped."""
    found: list[dict] = []
    seen: set[str] = set()
    for item in result.get("items") or []:
        nested = item.get("items") if item.get("type", "").endswith("carousel") else [item]
        for entry in nested or []:
            if entry.get("type") in ("google_shopping_paid", "related_searches"):
                continue
            cand = _candidate(entry)
            if cand and cand["listing_id"] not in seen:
                seen.add(cand["listing_id"])
                found.append(cand)
    return found[:MAX_CANDIDATES]


def parse_search_offers(result: dict) -> list[dict]:
    """EVERY priced offer in a products search, for competitor pricing. Unlike
    parse_candidates (the top 6 distinct listings, for matching), this keeps all of them
    (a depth-20 search returned 40 to 61 in the 2026-10-04 data check, each with a seller
    name): organic results plus carousels; ads and rows without a numeric price are skipped;
    the same listing from the same seller at the same price counts once. A marked-down offer keeps its "was" price."""
    offers: list[dict] = []
    seen: dict[tuple, dict] = {}

    def take(entry: dict) -> None:
        if entry.get("type") in ("google_shopping_paid", "related_searches"):
            return
        price, title = entry.get("price"), _clean(entry.get("title"))
        if not title or isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
            return
        seller = _clean(entry.get("seller"))
        key = (entry.get("product_id") or title, seller, price)
        was = entry.get("old_price")  # the struck-through price of a marked-down offer (8 of 44 in the 2026-10-14 archive)
        was = float(was) if isinstance(was, (int, float)) and not isinstance(was, bool) and was > price else None
        if key in seen:  # the same offer shown twice: only one copy may carry the "was" price (4 of the 8 in that archive)
            seen[key]["was_price"] = seen[key]["was_price"] or was
            return
        url = entry.get("shopping_url")
        images = [i for i in entry.get("product_images") or [] if isinstance(i, str) and i.startswith("https://")]
        seen[key] = {
            "title": title, "price": float(price), "currency": entry.get("currency"), "seller": seller,
            "listing_id": str(entry["product_id"]) if entry.get("product_id") else None,
            "url": url if isinstance(url, str) and url.startswith("https://") else None,
            "was_price": was,
            "image_url": images[0] if images else None,
        }
        offers.append(seen[key])

    for item in result.get("items") or []:
        for entry in (item.get("items") or []) if str(item.get("type", "")).endswith("carousel") else [item]:
            take(entry)
    return offers


def parse_product_info(result: dict) -> dict | None:
    item = next((i for i in result.get("items") or [] if i.get("type") == "product_info_element"), None)
    if item is None:
        return None
    specs = [
        {"group": _clean(s.get("block_name")), "name": _clean(s.get("specification_name")),
         "value": _clean(s.get("specification_value"))}
        for s in item.get("specifications") or []
        if s.get("specification_name") and s.get("specification_value")
        # Google lists every facet the product ISN'T ("Basketball Shoes: No",
        # seen live) — noise, not specifications.
        and _clean(s.get("specification_value")).lower() not in NEGATIVE_SPEC_VALUES
    ]
    sellers = []
    for s in item.get("sellers") or []:
        price = (s.get("price") or {}).get("current")
        sellers.append({
            "name": _clean(s.get("title")),
            "url": s.get("url") if str(s.get("url", "")).startswith("https://") else None,
            "price": price,
            "currency": (s.get("price") or {}).get("currency"),
            "availability": s.get("product_availability"),
            "rating": _rating(s.get("seller_rating")),
        })
    prices = [s["price"] for s in sellers if isinstance(s["price"], (int, float))]
    images = [u for u in (item.get("images") or []) if isinstance(u, str) and u.startswith("https://")]
    return {
        "listing_id": str(item.get("product_id") or ""),
        "title": _clean(item.get("title")),
        "description": _clean(item.get("description")),
        "images": images[:10],
        "features": [_clean(f) for f in (item.get("features") or []) if _clean(f)],
        "specifications": specs,
        "sellers": sellers[:10],
        "price_min": min(prices) if prices else None,
        "price_max": max(prices) if prices else None,
        "currency": next((s["currency"] for s in sellers if s["currency"]), None),
        "rating": _rating(item.get("rating")),
    }
