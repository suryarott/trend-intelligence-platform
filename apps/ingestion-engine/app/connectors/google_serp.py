"""Google's organic results for a phrase in the market's country, through DataForSEO's SERP API: where each website ranks.

Licensed data: we never fetch Google ourselves. Task based, like connectors/amazon_products.py: POST .../task_post (up to 100 searches a
call), then GET .../task_get/advanced/{id} (the full page: the regular format leaves out AI overviews, People also ask and the
like, seen in the 2026-12-09 probe; the format read is not charged, the search is); status 40601/40602 means still queued. The standard queue (priority 1) is the cheapest:
$0.0006 per 10 results (DataForSEO's pricing page, read 2026-12-09; their pages disagree on how depth is billed, so the run keeps the cost
each task reports). One location per market (the country), desktop: a sample, not what every searcher sees.

Kept per search: the organic results (rank_group = the place among organic results, rank_absolute = the place on the page, the domain,
the link and the title) and which other blocks the page showed (ai_overview, shopping, people_also_ask ...), because they push organic
result 1 down the page.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date

import httpx

from app.config import MARKET, settings
from app.raw_archive import archive

API_BASE = "https://api.dataforseo.com/v3/serp/google/organic"
READY, TASK_CREATED = 20000, 20100
PENDING = {40601, 40602}
POLL_SECONDS = 15
POST_CHUNK = 100
STANDARD = 1
DOMAIN = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
MAX_FEATURES = 12


@dataclass
class GoogleResult:
    rows: list[dict] = field(default_factory=list)  # one per search, for google_serp_snapshots
    failed: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def _link(value) -> str | None:
    return value[:500] if isinstance(value, str) and value.startswith(("https://", "http://")) else None


def parse_serp(phrase: str, captured_on: date, depth: int, items: list[dict]) -> dict:
    """One snapshot row: the organic results in order (a result without a valid domain is dropped) and the page's other block types."""
    results, features = [], []
    for item in items or []:
        kind = item.get("type")
        if kind == "organic":
            domain = str(item.get("domain") or "").lower().strip(".")
            if not DOMAIN.fullmatch(domain) or not isinstance(item.get("rank_group"), int):
                continue
            results.append({"rank": item["rank_group"], "position": item.get("rank_absolute"), "domain": domain,
                            "url": _link(item.get("url")), "title": (str(item.get("title") or "")[:200]) or None})
        elif isinstance(kind, str) and kind and kind not in features:
            features.append(kind[:40])
    results.sort(key=lambda r: r["rank"])
    return {"captured_on": captured_on, "phrase": phrase, "depth": depth, "results": results, "features": features[:MAX_FEATURES]}


class GoogleSerpConnector:
    def __init__(self) -> None:
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise RuntimeError("DataForSEO is not configured (DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD)")
        self._auth = (settings.dataforseo_login, settings.dataforseo_password)

    async def fetch_for(self, phrases: list[str], captured_on: date) -> GoogleResult:
        """One search per phrase. A phrase that fails or is still queued after settings.google_rank_poll_seconds is listed in `failed`."""
        result = GoogleResult()
        depth = settings.google_rank_depth
        async with httpx.AsyncClient(auth=self._auth, timeout=60.0) as client:
            ids: dict[str, str] = {}
            for start in range(0, len(phrases), POST_CHUNK):
                chunk = phrases[start : start + POST_CHUNK]
                try:
                    body = (await client.post(f"{API_BASE}/task_post", json=[
                        {"keyword": p, "location_code": MARKET.location_code, "language_code": MARKET.google_language, "device": "desktop",
                         "depth": depth, "priority": STANDARD} for p in chunk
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
            for _ in range(max(1, settings.google_rank_poll_seconds // POLL_SECONDS)):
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
                    await archive("api", "dataforseo_google", body)
                    if task.get("status_code") != READY:
                        result.failed.append(f"{phrase}: {task.get('status_code')} {task.get('status_message')}"[:160])
                        continue
                    items = ((task.get("result") or [{}])[0]).get("items") or []
                    result.rows.append(parse_serp(phrase, captured_on, depth, items))
            result.failed += [f"{p}: still queued after {settings.google_rank_poll_seconds} s" for p in pending]
        return result
