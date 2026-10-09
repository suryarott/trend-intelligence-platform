"""DataForSEO Clickstream Bulk Search Volume —
`keywords_data/clickstream_data/bulk_search_volume/live`. Chosen over the
Google-Ads-backed endpoint apps/ingestion-engine's dataforseo_keywords.py
already uses specifically for cost (docs/FORECASTING_ENGINE_PLAN.md §4's
pricing table): $0.012/task for up to 1,000 keywords works out to
$0.000012/keyword, roughly 5x cheaper than that sibling connector's
endpoint even before accounting for the fact that one allows batching to
1,000 keywords and the other effectively doesn't (apps/ingestion-engine's
own connector calls it with a handful of seed keywords, never batched to
its own 1,000/task ceiling).

Live-verified against a real DataForSEO account (2026-09-20): `keyword`/
`search_volume`/`monthly_searches` field names were correct, but
`task["result"]` is a list of one wrapper object PER location_code
(`{location_code, items_count, items: [...]}`), not a flat list of
keyword rows — the original code read `task["result"]` directly as if
each entry were itself a `{keyword, search_volume, ...}` row, so every
real response silently produced zero results (empty dict, no error) since
`item.get("keyword")` on a location wrapper is always None. Fixed by
unwrapping each location's own `items` list before iterating.

Feature-flagged off by default (dataforseo_connector_enabled), same
pattern as every real connector here.
"""

from __future__ import annotations

import httpx

from app.config import settings
from app.quota import try_reserve
from app.raw_archive import archive

API_URL = "https://api.dataforseo.com/v3/keywords_data/clickstream_data/bulk_search_volume/live"
SOURCE_NAME = "dataforseo_clickstream_bulk"

LOCATION_CODE = 2840  # United States — same code apps/ingestion-engine's connectors use
LANGUAGE_CODE = "en"

# §4's "always request max batch size" — this endpoint's own ceiling.
MAX_KEYWORDS_PER_TASK = 1000

RECENT_MONTHS = 3  # same naive recent-vs-prior comparison as dataforseo_keywords.py's _result_to_signal


class DataForSeoClickstreamConnector:
    def __init__(self) -> None:
        if not settings.dataforseo_connector_enabled:
            raise RuntimeError(
                "DataForSEO connector is disabled (dataforseo_connector_enabled=False) — "
                "requires your own DataForSEO account, a deliberate operator decision, not a bug."
            )
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise RuntimeError(
                "dataforseo_connector_enabled=True but dataforseo_login and/or dataforseo_password "
                "is not set — get them from the API Access tab at https://app.dataforseo.com/api-access."
            )
        self.cost_usd = 0.0  # what DataForSEO charged for the calls made through this object

    async def fetch_search_volume(self, keywords: list[str]) -> tuple[dict[str, dict], list[str]]:
        """Returns ({keyword: {search_volume, search_volume_growth_pct}}, errors).
        Chunks `keywords` into batches of MAX_KEYWORDS_PER_TASK — the
        caller is expected to have already deduped against the cache
        (app/keyword_cache.py) before calling this, so every keyword here
        is a genuine cache miss worth spending on.
        """
        results: dict[str, dict] = {}
        errors: list[str] = []

        chunks = [keywords[i : i + MAX_KEYWORDS_PER_TASK] for i in range(0, len(keywords), MAX_KEYWORDS_PER_TASK)]
        for chunk in chunks:
            if not await try_reserve(SOURCE_NAME, settings.dataforseo_daily_keyword_budget, period="day", cost=len(chunk)):
                errors.append(f"daily keyword budget exhausted before {len(chunk)}-keyword batch could run")
                break

            chunk_results, chunk_errors = await self._fetch_one_batch(chunk)
            results.update(chunk_results)
            errors.extend(chunk_errors)

        return results, errors

    async def _fetch_one_batch(self, keywords: list[str]) -> tuple[dict[str, dict], list[str]]:
        auth = (settings.dataforseo_login, settings.dataforseo_password)
        payload = [{"keywords": keywords, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE}]

        async with httpx.AsyncClient(auth=auth, timeout=30.0) as client:
            try:
                response = await client.post(API_URL, json=payload)
                # Not raise_for_status() before reading the body — same
                # reasoning as dataforseo_keywords.py: DataForSEO returns a
                # genuinely useful {status_code, status_message} body even
                # on 4xx responses.
                try:
                    body = response.json()
                except ValueError:
                    response.raise_for_status()
                    raise  # unreachable if raise_for_status already threw
                await archive("api", SOURCE_NAME, body)
                if body.get("status_code") != 20000:
                    return {}, [f"DataForSEO error {body.get('status_code')}: {body.get('status_message')}"]

                task = (body.get("tasks") or [{}])[0]
                self.cost_usd += float(task.get("cost") or 0)
                if task.get("status_code") != 20000:
                    return {}, [f"DataForSEO task error {task.get('status_code')}: {task.get('status_message')}"]
                # task["result"] is one wrapper PER location_code
                # ({location_code, items_count, items: [...]}), not a flat
                # list of keyword rows — we only ever request one
                # location_code, but the API still wraps it, so unwrap
                # every result entry's own `items` list rather than
                # treating `result` itself as the row list.
                result_locations = task.get("result") or []
                items = [item for location in result_locations for item in (location.get("items") or [])]
            except Exception as exc:  # noqa: BLE001 — isolate this batch's failure, same as every other connector
                return {}, [str(exc)]

        results = {}
        for item in items:
            keyword = (item.get("keyword") or "").strip()
            if not keyword:
                continue
            results[keyword] = {
                "search_volume": int(item.get("search_volume") or 0),
                "search_volume_growth_pct": _growth_pct(item.get("monthly_searches") or []),
            }
        return results, []


def _growth_pct(monthly_searches: list[dict]) -> float | None:
    """Same naive recent-N-months-vs-prior comparison as
    dataforseo_keywords.py's _result_to_signal — not a forecast, just a
    directional signal DemandSignal (§3.2) treats as one input among
    several. None (not 0) when there isn't enough history to compare,
    so the caller can tell "flat" from "unknown" — see keyword_cache.py.

    DataForSEO lists the months NEWEST first (checked against the stored responses, 2026-10-08);
    this used to take the last three list entries as "recent", which are the oldest, so every
    growth came out with the wrong sign (camping gear in October: +84% instead of -80%). The
    months are sorted here so the order of the list can never matter."""
    monthly_searches = sorted(monthly_searches, key=lambda m: (m.get("year") or 0, m.get("month") or 0))
    if len(monthly_searches) <= RECENT_MONTHS:
        return None
    recent = sum(m.get("search_volume") or 0 for m in monthly_searches[-RECENT_MONTHS:]) / RECENT_MONTHS
    older_slice = monthly_searches[:-RECENT_MONTHS]
    older = sum(m.get("search_volume") or 0 for m in older_slice) / max(len(older_slice), 1)
    if older <= 0:
        return None
    return round((recent - older) / older * 100, 2)
