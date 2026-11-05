"""Amazon US search results for a phrase, through DataForSEO's Merchant API: one snapshot of what a shopper sees.

Probed live 2026-10-07 (docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md): $0.003 a search for about 54 listings with title, price, rating and
review count, Amazon's own rounded "bought in the past month" (on 91% of listings), best-seller and Amazon's-choice flags, and the ASIN.
Deal labels (special_offers: coupons, "Save 7%", Prime prices) were on 21 of 59 results in the 2026-10-13 archive; kept since 2026-10-15.
Task based: POST .../task_post (up to 100 searches a call), then GET .../task_get/advanced/{id}; status 40601/40602 means still queued.
The same ASIN repeats inside one search (sponsored and variation rows): the best-ranked row is kept.
`rank` is the place on the whole page (`rank_absolute`, sponsored slots included); `organic_rank` is the place among organic results only
(`rank_group`), what the rank tracker shows (checked 2026-11-01: on amazon.in most organic listings sit 3 to 7 places lower on the page than
among organic results).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date

import httpx

from app.config import MARKET, settings
from app.raw_archive import archive

API_BASE = "https://api.dataforseo.com/v3/merchant/amazon/products"
LOCATION_CODE = MARKET.location_code
LANGUAGE_CODE = MARKET.amazon_language  # en_US reads amazon.com, en_IN amazon.in
READY, TASK_CREATED = 20000, 20100
PENDING = {40601, 40602}  # queued or in progress
POLL_SECONDS = 6
POST_CHUNK = 100
ASIN = re.compile(r"[A-Z0-9]{10}")  # Amazon's ids: the page links to /dp/<asin>, so nothing else is kept


@dataclass
class AmazonResult:
    rows: list[dict] = field(default_factory=list)
    sponsored: list[dict] = field(default_factory=list)  # parse_sponsored rows, for amazon_sponsored_snapshots
    related: list[dict] = field(default_factory=list)  # parse_related rows, for amazon_related_searches
    failed: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def image_link(value) -> str | None:
    """An https image link, else None: the page shows it as an <img>, so nothing else (http, data:, javascript:) is kept."""
    return value if isinstance(value, str) and value.startswith("https://") and len(value) <= 1000 else None


def deal_labels(raw) -> list[str]:
    """Amazon's deal labels on a result ("You pay $109.99  with coupon (some sizes/colors)", "Save 7%", "Exclusive Prime price"), spaces
    tidied, at most 3, for the Deals page (app/deals.py in the API)."""
    labels = [" ".join(str(v).split())[:120] for v in raw or [] if isinstance(v, str) and v.strip()]
    return list(dict.fromkeys(labels))[:3]


def parse_listings(phrase: str, captured_on: date, items: list[dict]) -> list[dict]:
    """Snapshot rows for one search: organic Amazon listings only, one row per valid ASIN (its best-ranked), in rank order."""
    best: dict[str, dict] = {}
    for item in items or []:
        asin = item.get("data_asin")
        if item.get("type") != "amazon_serp" or not ASIN.fullmatch(asin or ""):
            continue
        rank = item.get("rank_absolute")
        if asin in best and (rank or 10**6) >= (best[asin]["rank"] or 10**6):
            continue
        rating = item.get("rating") or {}
        best[asin] = {
            "captured_on": captured_on, "phrase": phrase, "asin": asin, "rank": rank, "organic_rank": item.get("rank_group"), "title": (item.get("title") or "")[:300] or None,
            "price": item.get("price_from"), "rating": rating.get("value"), "reviews": rating.get("votes_count"),
            "bought_past_month": item.get("bought_past_month"),
            "best_seller": bool(item.get("is_best_seller")), "amazon_choice": bool(item.get("is_amazon_choice")),
            "special_offers": deal_labels(item.get("special_offers")), "image_url": image_link(item.get("image_url")),
        }
    return sorted(best.values(), key=lambda r: r["rank"] or 10**6)


def parse_sponsored(phrase: str, captured_on: date, items: list[dict]) -> list[dict]:
    """The sponsored (ad) listings of one search: one row per valid ASIN, its best place on the whole page, best first. Kept apart from the
    organic rows so the pages that read listings never see an ad; the rank tracker shows them as "sponsored #n"."""
    best: dict[str, int] = {}
    for item in items or []:
        asin, rank = item.get("data_asin"), item.get("rank_absolute")
        if item.get("type") != "amazon_paid" or not ASIN.fullmatch(asin or "") or not isinstance(rank, int):
            continue
        best[asin] = min(rank, best.get(asin, rank))
    return [{"captured_on": captured_on, "phrase": phrase, "asin": a, "page_rank": r} for a, r in sorted(best.items(), key=lambda kv: kv[1])]


def parse_related(phrase: str, captured_on: date, items: list[dict]) -> list[dict]:
    """Amazon's own "related searches" on one search, lower case, in Amazon's order, at most 100 characters, each once and never the phrase
    itself: the rank tracker suggests them as phrases to track."""
    seen: dict[str, int] = {}
    for block in items or []:
        if block.get("type") != "related_searches":
            continue
        for element in block.get("items") or []:
            text = " ".join(str((element or {}).get("title") or "").lower().split())[:100] if isinstance(element, dict) else ""
            if text and text != phrase and text not in seen:
                seen[text] = len(seen)
    return [{"captured_on": captured_on, "phrase": phrase, "related": t, "position": i} for t, i in seen.items()]


class AmazonProductsConnector:
    def __init__(self) -> None:
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise RuntimeError("DataForSEO is not configured (DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD)")
        self._auth = (settings.dataforseo_login, settings.dataforseo_password)

    async def fetch_for(self, phrases: list[str], captured_on: date) -> AmazonResult:
        """One search per phrase. A phrase that fails or is still queued after settings.amazon_poll_seconds is listed in `failed`."""
        result = AmazonResult()
        async with httpx.AsyncClient(auth=self._auth, timeout=60.0) as client:
            ids: dict[str, str] = {}
            for start in range(0, len(phrases), POST_CHUNK):
                chunk = phrases[start : start + POST_CHUNK]
                try:
                    body = (await client.post(f"{API_BASE}/task_post", json=[
                        {"keyword": p, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE, "depth": settings.amazon_depth, "priority": 2} for p in chunk
                    ])).json()
                except Exception as exc:  # noqa: BLE001 - a failed post leaves these phrases for the next run
                    result.failed += [f"{p}: {type(exc).__name__}: {exc}"[:160] for p in chunk]
                    continue
                for phrase, task in zip(chunk, body.get("tasks") or []):
                    result.cost_usd += float(task.get("cost") or 0)
                    if task.get("status_code") == TASK_CREATED:
                        ids[phrase] = task["id"]
                    else:
                        result.failed.append(f"{phrase}: {task.get('status_code')} {task.get('status_message')}"[:160])
            pending = dict(ids)
            for _ in range(max(1, settings.amazon_poll_seconds // POLL_SECONDS)):
                if not pending:
                    break
                await asyncio.sleep(POLL_SECONDS)
                for phrase, task_id in list(pending.items()):
                    try:
                        body = (await client.get(f"{API_BASE}/task_get/advanced/{task_id}")).json()
                    except Exception:  # noqa: BLE001 - try again next round
                        continue
                    task = (body.get("tasks") or [{}])[0]
                    if task.get("status_code") in PENDING:
                        continue
                    pending.pop(phrase)
                    await archive("api", "dataforseo_amazon", body)
                    if task.get("status_code") != READY:
                        result.failed.append(f"{phrase}: {task.get('status_code')} {task.get('status_message')}"[:160])
                        continue
                    items = ((task.get("result") or [{}])[0]).get("items") or []
                    result.rows += parse_listings(phrase, captured_on, items)
                    result.sponsored += parse_sponsored(phrase, captured_on, items)
                    result.related += parse_related(phrase, captured_on, items)
            result.failed += [f"{p}: still queued after {settings.amazon_poll_seconds} s" for p in pending]
        return result
