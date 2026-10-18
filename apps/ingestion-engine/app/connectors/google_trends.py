"""Google Trends source adapter (§12, §33) — relocated verbatim from
apps/api/app/connectors/google_trends.py as part of the ingestion-engine
split; the fetch logic itself is unchanged (still real, still verified
live against trends.google.com — see the original module's docstring
history), only *where it runs* and *what it does with the result* moved:
apps/api no longer holds this code or calls it, and results land in
staged_raw_signals (app/db.py) instead of being handed straight to
apps/api's own ingest_raw_signals() in the same process.

Real, live implementation via `pytrends` (an unofficial client scraping
trends.google.com's own public frontend — there is no official Google
Trends API). Feature-flagged off by default: turning this on is a real
ToS-exposure decision the operator makes deliberately by setting
GOOGLE_TRENDS_CONNECTOR_ENABLED=true, not something this code defaults to.

Two routes to the same data, producing identical signals (same text, same external_id,
so they dedupe against each other):
  - DataForSEO's Google Trends data (paid, ~$0.011 a keyword, reliable from our server):
    used first for the CLIENTS' own product keywords, capped per day.
  - pytrends (below, free): the backup for those, and the only route for the fixed
    watchlist. From a cloud address Google refuses most of its calls, so it is spaced out
    and a refused keyword is simply retried at the next run.
A keyword collected today is not fetched again today by either route.

What this actually pulls, and why (verified live against the real
trends.google.com backend while originally building this):
`trending_searches()`/`today_searches()` currently 404 (a known, long-
standing breakage in this unofficial library) — not used. `interest_over_
time()` and `related_queries()` both work, returning real relative
search-interest and real "rising" queries. So this is seeded-keyword
tracking, not open-ended discovery: real data, narrower scope.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, timezone, datetime

import httpx

from app.config import MARKET, settings
from app.query_sets import client_keywords
from app.quota import done_today, mark_done, try_reserve
from app.raw_archive import archive

logger = logging.getLogger(__name__)

# One or two representative keywords per §14 category (trend-intelligence-
# platform's own CATEGORY_TAXONOMY, apps/api/app/llm.py) — a starting,
# deliberately small watchlist, not a claim of category coverage. Each
# keyword costs one interest_over_time + one related_queries call, and
# pytrends has no documented rate limit, only an empirically-hit 429
# after a handful of rapid calls (see REQUEST_DELAY_SECONDS) — a long
# list risks the whole run getting rate-limited partway through.
SEED_KEYWORDS: list[str] = [
    "running shoes",
    "recovery sandals",
    "skincare routine",
    "protein powder",
    "hiking gear",
    "wireless earbuds",
]

RISING_PER_KEYWORD = 5
# 2026-10-03: from 2s. From an AWS address Google refused 4 of 6 keywords asked
# 2s apart (HTTP 429). Runs are every 6 hours now, so a slow run costs nothing.
REQUEST_DELAY_SECONDS = 15.0
# §12's "signal_engagement" is source-relative; Google Trends' own scale is
# 0-100, which would be dwarfed by Reddit's upvote counts if summed
# unscaled — this multiplier brings it into a comparable order of
# magnitude. A documented normalization choice; the underlying 0-100
# value is real.
INTEREST_ENGAGEMENT_SCALE = 20
BREAKOUT_VALUE = 5000  # Google reports "Breakout" (>5000% growth) as this string, not a number.

SOURCE_NAME = "google_trends"


def _plan(done: set[str]) -> tuple[list[str], list[str]]:
    """(the clients' keywords to fetch via DataForSEO first, the whole run in order). The
    clients' products come first, a few per run since Google refuses fast callers, then the
    fixed watchlist; anything already collected today is skipped."""
    own = [k for k in client_keywords() if k not in done][: settings.google_trends_client_keywords_per_run]
    return own, own + [k for k in SEED_KEYWORDS if k not in own and k not in done]


DFS_URL = "https://api.dataforseo.com/v3/keywords_data/google_trends/explore/live"
DFS_BUDGET_KEY = "google_trends_dataforseo"
DONE_KEY = "google_trends"
LOCATION_CODE = MARKET.location_code


def _is_plausible_rising(seed: str, query: str, growth: int) -> bool:
    """Google's "rising" lists for a low-volume term include unrelated breakouts
    ("learn golang" beside "protein powder", up 91350%). Drop a query that shares
    no word with the seed AND grew at breakout scale; keep everything else."""
    if growth < BREAKOUT_VALUE:
        return True
    words = lambda text: {w for w in text.lower().replace("-", " ").split() if len(w) >= 3}  # noqa: E731
    return bool(words(seed) & words(query))


def _growth(raw) -> int:
    return BREAKOUT_VALUE if str(raw).strip().lower() == "breakout" else int(raw)


def _build_signals(keyword: str, today: date, latest: int | None, rising: list[tuple[str, int]], collector: str) -> list[dict]:
    """The signals for one keyword, the same whichever route fetched it."""
    results: list[dict] = []
    if latest is not None:
        results.append(
            {
                "source": SOURCE_NAME,
                "external_id": f"interest-{keyword}-{today.isoformat()}",
                "raw_text": f"Search interest in \"{keyword}\" is at {latest}/100 relative to its own "
                f"trailing 7 days (Google Trends, US).",
                "engagement": latest * INTEREST_ENGAGEMENT_SCALE,
                "query": keyword,
                "metrics": {"interest": latest},
                "collector": collector,
            }
        )
    for query_text, growth in [(q, g) for q, g in rising if _is_plausible_rising(keyword, q, g)][:RISING_PER_KEYWORD]:
        results.append(
            {
                "source": SOURCE_NAME,
                "external_id": f"rising-{keyword}-{query_text}-{today.isoformat()}",
                "raw_text": f"\"{query_text}\" is a rising search query related to \"{keyword}\" "
                f"(Google Trends, US) — up {growth}% relative to the prior period.",
                "engagement": growth,
                "query": keyword,
                "metrics": {"growth_pct": growth},
                "collector": collector,
            }
        )
    return results


class GoogleTrendsConnector:
    def __init__(self) -> None:
        if not settings.google_trends_connector_enabled:
            raise RuntimeError(
                "Google Trends connector is disabled (google_trends_connector_enabled=False) — "
                "a deliberate ToS-exposure decision the operator makes explicitly, not a bug."
            )
        from app import pytrends_compat

        pytrends_compat.apply()
        from pytrends.request import TrendReq

        self._client = TrendReq(hl=MARKET.google_hl, tz=MARKET.google_tz, retries=2, backoff_factor=5)
        self.cost_usd = 0.0  # real DataForSEO spend this run
        self.dataforseo_calls = 0

    async def fetch_signals(self) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals-shaped dicts, keywords that failed). A failed
        keyword contributes nothing rather than a fabricated placeholder row."""
        today = datetime.now(timezone.utc).date()
        items: list[dict] = []
        failed: list[str] = []
        done = await done_today(DONE_KEY)

        own, plan = _plan(done)

        pytrends_calls = 0
        for keyword in plan:
            got = await self._fetch_dataforseo(keyword, today) if keyword in own else None
            if got is None:
                if pytrends_calls:
                    await asyncio.sleep(REQUEST_DELAY_SECONDS)  # spaced: Google refuses fast callers
                pytrends_calls += 1
                try:
                    got = await asyncio.to_thread(self._fetch_keyword, keyword, today)
                except Exception as exc:  # noqa: BLE001 — one keyword's failure isolated; retried next run
                    await archive("ingestion", "pytrends", {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}, keyword=keyword, status="failed")
                    failed.append(keyword)
                    continue
                raw = getattr(self, "_raw", {}).pop(keyword, None)
                if raw is not None:
                    await archive("ingestion", "pytrends", raw, keyword=keyword)  # what Google returned, before it is boiled down to signals
            items.extend(got)
            await mark_done(DONE_KEY, keyword)

        return items, failed

    async def fetch_for(self, keywords: list[str], max_cost_usd: float) -> tuple[list[dict], list[str]]:
        """An on-demand pull for just these keywords (a client's new products): through DataForSEO only, without
        the per-day cap of the scheduled run (the caller's budget is the limit) and without the slow pytrends
        fallback. Returns (signals, keywords not fetched: refused, or over the budget)."""
        today = datetime.now(timezone.utc).date()
        done = await done_today(DONE_KEY)
        items: list[dict] = []
        failed: list[str] = []
        for keyword in keywords:
            if keyword in done:
                continue  # collected earlier today: nothing to add
            if self.cost_usd >= max_cost_usd:
                failed.append(keyword)
                continue
            got = await self._fetch_dataforseo(keyword, today, capped=False)
            if got is None:
                failed.append(keyword)
                continue
            items.extend(got)
            await mark_done(DONE_KEY, keyword)
        return items, failed

    async def _fetch_dataforseo(self, keyword: str, today: date, capped: bool = True) -> list[dict] | None:
        """DataForSEO's Google Trends data for one keyword, last 7 days. None means this route
        is unavailable right now (not configured, over today's budget, or the call failed) and
        the caller falls back to pytrends."""
        if not (settings.dataforseo_connector_enabled and settings.dataforseo_login and settings.dataforseo_password):
            return None
        if capped and not await try_reserve(DFS_BUDGET_KEY, settings.google_trends_dataforseo_keywords_per_day, period="day"):
            return None
        task = {
            "keywords": [keyword], "location_code": LOCATION_CODE, "language_code": "en", "time_range": "past_7_days",
            "item_types": ["google_trends_graph", "google_trends_queries_list"],
        }
        saved = False
        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                response = await client.post(DFS_URL, auth=(settings.dataforseo_login, settings.dataforseo_password), json=[task])
            try:
                body = response.json()
            except ValueError:
                body = {"http_status": response.status_code, "text": response.text[:2000]}
            await archive("ingestion", "dataforseo_trends", body, keyword=keyword)  # saved whatever the answer, a refusal included
            saved = True
            first = (body.get("tasks") or [{}])[0]
            if response.status_code >= 400 or body.get("status_code") != 20000 or first.get("status_code") != 20000:
                raise RuntimeError(f"{first.get('status_code')}: {first.get('status_message')}")
        except Exception as exc:  # noqa: BLE001
            logger.warning("google_trends via DataForSEO failed for %r, falling back to pytrends: %s", keyword, exc)
            if not saved:  # the call never got an answer (network error): record that it was made
                await archive("ingestion", "dataforseo_trends", {"error": str(exc)[:500]}, keyword=keyword, status="failed")
            return None
        self.cost_usd += float(first.get("cost") or 0)
        self.dataforseo_calls += 1

        result_items = ((first.get("result") or [{}])[0]).get("items") or []
        graph = next((i for i in result_items if i.get("type") == "google_trends_graph"), None)
        readings = [v for p in (graph or {}).get("data") or [] for v in (p.get("values") or [])[:1] if v is not None]
        latest = int(readings[-1]) if readings else None  # the last real reading: quiet hours are null
        queries = next((i for i in result_items if i.get("type") == "google_trends_queries_list"), None)
        rising = [
            (str(r["query"]), _growth(r["value"]))
            for r in ((queries or {}).get("data") or {}).get("rising") or []
            if r.get("query") is not None and r.get("value") is not None
        ]
        return _build_signals(keyword, today, latest, rising, "dataforseo_trends")

    def _fetch_keyword(self, keyword: str, today: date) -> list[dict]:
        self._client.build_payload([keyword], timeframe="now 7-d", geo=MARKET.google_geo)

        interest_df = self._client.interest_over_time()
        latest = int(interest_df[keyword].iloc[-1]) if not interest_df.empty else None

        related = self._client.related_queries().get(keyword, {})
        rising_df = related.get("rising")
        rising = [] if rising_df is None else [(str(row["query"]), _growth(row["value"])) for _, row in rising_df.iterrows()]
        if not hasattr(self, "_raw"):
            self._raw = {}
        self._raw[keyword] = {
            "interest_over_time": interest_df.reset_index().to_dict("records"),
            "related_queries": {k: (None if v is None else v.to_dict("records")) for k, v in related.items()},
        }
        return _build_signals(keyword, today, latest, rising, "pytrends")
