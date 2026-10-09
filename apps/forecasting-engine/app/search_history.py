"""Monthly search history from DataForSEO `dataforseo_labs/google/historical_search_volume/live`
(docs/DATAFORSEO_TRAINING_DATA_PLAN.md step 3). Pure parsing and batching; the paid calls are made by
scripts/backfill_search_history.py.

Facts from the 2026-10-08 probe: up to 700 keywords per call, $0.012 per call plus $0.00012 per keyword
returned; months come NEWEST first; a month Google has no figure for is absent from the list (not null);
a keyword Google has nothing for is absent from the response and is not charged.
"""

from __future__ import annotations

MAX_KEYWORDS_PER_CALL = 700
SOURCE = "dataforseo_historical_search_volume"


def month_number(year: int, month: int) -> int:
    """Months counted from year 0, so consecutive months differ by one."""
    return year * 12 + (month - 1)


def batches(keywords: list[str], size: int = MAX_KEYWORDS_PER_CALL) -> list[list[str]]:
    return [keywords[i : i + size] for i in range(0, len(keywords), size)]


def parse_items(requested: list[str], body: dict) -> list[dict]:
    """One history response -> one record per REQUESTED keyword: {keyword, cpc, competition, months: [[month_number, volume], ...]}
    oldest first. A requested keyword the API returned nothing for gets empty months, so the caller can
    record it as done and not ask (and pay) again."""
    task = (body.get("tasks") or [{}])[0]
    found: dict[str, dict] = {}
    for result in task.get("result") or []:
        for item in result.get("items") or []:
            info = item.get("keyword_info") or {}
            months = sorted(
                [month_number(m["year"], m["month"]), m["search_volume"]]
                for m in info.get("monthly_searches") or []
                if m.get("search_volume") is not None
            )
            found[(item.get("keyword") or "").strip().lower()] = {
                "cpc": info.get("cpc"), "competition": info.get("competition"), "months": months,
            }
    return [{"keyword": k, **found.get(k, {"cpc": None, "competition": None, "months": []})} for k in requested]
