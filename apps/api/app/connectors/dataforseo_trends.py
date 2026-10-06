"""DataForSEO Google Trends (Explore, live mode) — the data behind the
client-facing Market Research screen (app/routers/research.py).

Verified against live calls on 2026-10-03 (not guessed):
- POST /v3/keywords_data/google_trends/explore/live, 1-5 keywords. One call
  returns every section we show and costs $0.011 (live, seen in `cost`).
- item_types: google_trends_graph (interest over time), google_trends_map
  (by region), google_trends_topics_list and google_trends_queries_list
  (related, each with "top" and "rising"). The two related lists are only
  accepted for a SINGLE keyword (status 40501 "Invalid Field: 'item_types'"
  otherwise), so a comparison asks for graph + map only.
- Values are Google's 0-100 index, scaled to the highest point across ALL
  keywords in the call, so comparing keywords is meaningful.
- With several keywords the map comes back as the combined item plus one
  item per keyword; the combined one has the most keywords.
- The newest graph point is the current, incomplete period
  (missing_data true) and is left out.
- Rising related values are percent growth ("650" = +650%).
- Granularity follows the range: 90 days daily, 12 months and 5 years weekly.
"""

from __future__ import annotations

import calendar
from datetime import date

import httpx

from app.config import settings
from app.raw_archive import archive

URL = "https://api.dataforseo.com/v3/keywords_data/google_trends/explore/live"
READY = 20000
TIME_RANGES = ("past_90_days", "past_12_months", "past_5_years")
RELATED_LIMIT = 10
REGION_LIMIT = 10
RISING_PCT, FALLING_PCT = 15.0, -15.0
MIN_SEASONAL_POINTS = 100  # ~2 years of weekly points before a "peaks in" claim
MIN_SEASONAL_LIFT = 1.3  # best month must beat the overall average by 30%


class TrendsNotConfiguredError(RuntimeError):
    pass


class TrendsAPIError(RuntimeError):
    pass


class TrendsAPI:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise TrendsNotConfiguredError(
                "DataForSEO isn't configured on this deployment (DATAFORSEO_LOGIN / DATAFORSEO_PASSWORD)."
            )
        self._client = client
        self._auth = (settings.dataforseo_login, settings.dataforseo_password)

    async def explore(self, keywords: list[str], location_code: int | None, time_range: str) -> tuple[dict, float]:
        """Returns (result, cost_usd). location_code None = worldwide."""
        item_types = ["google_trends_graph", "google_trends_map"]
        if len(keywords) == 1:
            item_types += ["google_trends_topics_list", "google_trends_queries_list"]
        task: dict = {"keywords": keywords, "language_code": "en", "time_range": time_range, "item_types": item_types}
        if location_code is not None:
            task["location_code"] = location_code
        owns = self._client is None
        client = self._client or httpx.AsyncClient(timeout=90.0)
        try:
            response = await client.post(URL, auth=self._auth, json=[task])
        finally:
            if owns:
                await client.aclose()
        if response.status_code >= 400:
            await archive("api", "dataforseo_trends", {"http_status": response.status_code, "text": response.text[:2000]}, status="failed")
            raise TrendsAPIError(f"DataForSEO HTTP {response.status_code}: {response.text[:300]}")
        body = response.json()
        first = (body.get("tasks") or [{}])[0]
        await archive("api", "dataforseo_trends", body)  # saved before the checks, so a refused call leaves a record too
        if body.get("status_code") != READY or first.get("status_code") != READY:
            raise TrendsAPIError(f"DataForSEO {first.get('status_code')}: {first.get('status_message')}")
        return (first.get("result") or [{}])[0], float(first.get("cost") or 0)


# --- parsing ------------------------------------------------------------------


def _num(value) -> int:
    """Google leaves a blank (null) where a keyword had too little search volume to measure: no
    measurable interest, so 0. (An unexpected null used to crash the report, 2026-10-05.)"""
    return 0 if value is None else int(value)


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _summary(keyword: str, dates: list[date], values: list[int], step_days: int) -> dict:
    window = max(1, round(28 / step_days))  # "recent" = the last 4 weeks, whatever the granularity
    latest = _mean(values[-window:])
    previous = _mean(values[-2 * window : -window])
    change = round((latest - previous) / previous * 100, 1) if previous > 0 else None
    direction = "steady" if change is None else "rising" if change >= RISING_PCT else "falling" if change <= FALLING_PCT else "steady"
    average = _mean(values)
    peak_i = max(range(len(values)), key=values.__getitem__)

    peak_month = None
    if len(values) >= MIN_SEASONAL_POINTS and average > 0:
        by_month: dict[int, list[int]] = {}
        for d, v in zip(dates, values):
            by_month.setdefault(d.month, []).append(v)
        best = max(by_month, key=lambda m: _mean(by_month[m]))
        if _mean(by_month[best]) >= MIN_SEASONAL_LIFT * average:
            peak_month = calendar.month_name[best]

    headline = f"Search interest in “{keyword}” is {direction}"
    if change is not None:
        headline += f" ({change:+.0f}% over the last 4 weeks versus the 4 before)"
    headline += "."
    if peak_month:
        headline += f" It usually peaks in {peak_month}."
    return {
        "keyword": keyword, "latest": round(latest), "change_pct": change, "direction": direction,
        "average": round(average), "peak_date": dates[peak_i].isoformat(), "peak_value": values[peak_i],
        "peak_month": peak_month, "headline": headline,
    }


def _related(items: list[dict], kind: str) -> dict | None:
    item = next((i for i in items if i.get("type") == kind), None)
    if item is None:
        return None
    data = item.get("data") or {}
    if kind == "google_trends_queries_list":
        shape = lambda r: {"name": r.get("query"), "value": r.get("value")}  # noqa: E731
    else:
        shape = lambda r: {"name": r.get("topic_title"), "kind": r.get("topic_type"), "value": r.get("value")}  # noqa: E731
    return {side: [shape(r) for r in (data.get(side) or [])[:RELATED_LIMIT] if shape(r)["name"]] for side in ("top", "rising")}


def parse_report(result: dict, keywords: list[str]) -> dict:
    """The explore result -> what the screen shows. Raises TrendsAPIError when
    Google returned no graph at all (a keyword with no search volume)."""
    items = result.get("items") or []
    graph = next((i for i in items if i.get("type") == "google_trends_graph"), None)
    points = [p for p in (graph or {}).get("data") or [] if not p.get("missing_data") and p.get("values")]
    if len(points) < 2:
        raise TrendsAPIError("Google Trends has too little data for that search — try a broader keyword.")

    dates = [date.fromisoformat(p["date_from"]) for p in points]
    step_days = max(1, (dates[1] - dates[0]).days)
    rows = [[_num(v) for v in p["values"]] for p in points]
    series = [{"date": d.isoformat(), "values": dict(zip(keywords, row))} for d, row in zip(dates, rows)]
    summaries = [_summary(kw, dates, [row[i] if i < len(row) else 0 for row in rows], step_days) for i, kw in enumerate(keywords)]

    maps = [i for i in items if i.get("type") == "google_trends_map"]
    combined = max(maps, key=lambda i: len(i.get("keywords") or []), default=None)
    regions = [
        {"region": r.get("geo_name"), "values": dict(zip(keywords, [_num(v) for v in r.get("values") or []]))}
        for r in (combined or {}).get("data") or []
        if r.get("geo_name") and any(r.get("values") or [])
    ]
    regions = [r for r in regions if any(r["values"].values())]
    regions.sort(key=lambda r: -max(r["values"].values()))

    return {
        "keywords": keywords,
        "series": series,
        "summary": summaries,
        "regions": regions[:REGION_LIMIT],
        "related_queries": _related(items, "google_trends_queries_list"),
        "related_topics": _related(items, "google_trends_topics_list"),
        "check_url": result.get("check_url"),
    }
