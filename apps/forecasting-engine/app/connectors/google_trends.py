"""One keyword's weekly Google Trends interest (0-100, five years), for the
market-trend refresh (app/jobs/market_trend_refresh.py).

Two providers for the same Google data, tried in the order of
settings.market_trend_providers (default "dataforseo,pytrends"):

  dataforseo  POST /v3/keywords_data/google_trends/explore/live, graph only,
              $0.011 a call (seen live 2026-10-03), limited by
              market_trend_daily_dataforseo_calls. Reliable from our server.
  pytrends    free, but an unofficial scraper of trends.google.com: from our AWS
              address Google refuses about half the calls (HTTP 429), so calls
              are spaced market_trend_pytrends_delay_seconds apart and a refusal
              just means "no reading this week".

The newest point is the current, incomplete week and is dropped. Never invents
data: when every provider fails the error says why and the job records it.
"""

from __future__ import annotations

import asyncio
import time
from datetime import date

import httpx

from app.config import MARKET, settings
from app.quota import try_reserve
from app.raw_archive import archive

URL = "https://api.dataforseo.com/v3/keywords_data/google_trends/explore/live"
READY = 20000
LOCATION_CODE = MARKET.location_code
TIME_RANGE = "past_5_years"  # weekly points, same price as 12 months, and gives year-over-year

_last_pytrends_call = 0.0


class TrendFetchError(RuntimeError):
    pass


async def fetch_weekly_interest(keyword: str) -> tuple[list[tuple[date, int]], str, float]:
    """(weekly [(week start, interest)], provider used, cost in USD)."""
    errors: list[str] = []
    for provider in (p.strip() for p in settings.market_trend_providers.split(",") if p.strip()):
        try:
            if provider == "dataforseo":
                return await _dataforseo(keyword)
            if provider == "pytrends":
                return await _pytrends(keyword)
            errors.append(f"unknown provider {provider!r}")
        except Exception as exc:  # noqa: BLE001 — try the next provider
            errors.append(f"{provider}: {exc}")
    raise TrendFetchError("; ".join(errors) or "no provider configured")


async def _dataforseo(keyword: str) -> tuple[list[tuple[date, int]], str, float]:
    if not settings.dataforseo_connector_enabled or not settings.dataforseo_login or not settings.dataforseo_password:
        raise TrendFetchError("DataForSEO is not configured")
    if not await try_reserve("dataforseo_trends", settings.market_trend_daily_dataforseo_calls, period="day"):
        raise TrendFetchError("daily DataForSEO Trends budget reached")
    task = {
        "keywords": [keyword], "location_code": LOCATION_CODE, "language_code": "en",
        "time_range": TIME_RANGE, "item_types": ["google_trends_graph"],
    }
    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(URL, auth=(settings.dataforseo_login, settings.dataforseo_password), json=[task])
    if response.status_code >= 400:
        await archive("forecasting", "dataforseo_trends", {"http_status": response.status_code, "text": response.text[:2000]}, keyword=keyword, status="failed")
        raise TrendFetchError(f"HTTP {response.status_code}: {response.text[:200]}")
    body = response.json()
    first = (body.get("tasks") or [{}])[0]
    await archive("forecasting", "dataforseo_trends", body, keyword=keyword)  # saved before the checks: a refused call leaves a record too
    if body.get("status_code") != READY or first.get("status_code") != READY:
        raise TrendFetchError(f"{first.get('status_code')}: {first.get('status_message')}")
    graph = next((i for i in ((first.get("result") or [{}])[0].get("items") or []) if i.get("type") == "google_trends_graph"), None)
    points = [p for p in (graph or {}).get("data") or [] if not p.get("missing_data") and p.get("values")]
    series = [(date.fromisoformat(p["date_from"]), int(p["values"][0] or 0)) for p in points]
    return series, "dataforseo", float(first.get("cost") or 0)


def _pytrends_sync(keyword: str) -> tuple[list[tuple[date, int]], list[dict]]:
    """(weekly series, the rows Google returned, for the raw archive)."""
    from app import pytrends_compat

    pytrends_compat.apply()
    from pytrends.request import TrendReq  # imported here: only the fallback needs pandas/pytrends

    client = TrendReq(hl=MARKET.google_hl, tz=0, timeout=(10, 30))
    client.build_payload([keyword], timeframe="today 5-y", geo=MARKET.google_geo)
    frame = client.interest_over_time()
    if frame.empty:
        return [], []
    raw = frame.reset_index().to_dict("records")
    if "isPartial" in frame:
        frame = frame[~frame["isPartial"].astype(bool)]
    return [(stamp.date(), int(value)) for stamp, value in frame[keyword].items()], raw


async def _pytrends(keyword: str) -> tuple[list[tuple[date, int]], str, float]:
    global _last_pytrends_call
    wait = settings.market_trend_pytrends_delay_seconds - (time.monotonic() - _last_pytrends_call)
    if wait > 0:
        await asyncio.sleep(wait)
    try:
        series, raw = await asyncio.to_thread(_pytrends_sync, keyword)
    except Exception as exc:
        await archive("forecasting", "pytrends", {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}, keyword=keyword, status="failed")
        raise
    finally:
        _last_pytrends_call = time.monotonic()
    await archive("forecasting", "pytrends", raw, keyword=keyword)
    return series, "pytrends", 0.0
