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
from datetime import date, timezone, datetime

from app.config import settings
from app.query_sets import client_keywords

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


def _seeds() -> list[str]:
    """The clients' products first (a few per run: Google refuses fast callers),
    then the fixed watchlist."""
    own = client_keywords()[: settings.google_trends_client_keywords_per_run]
    return own + [k for k in SEED_KEYWORDS if k not in own]


def _is_plausible_rising(seed: str, query: str, growth: int) -> bool:
    """Google's "rising" lists for a low-volume term include unrelated breakouts
    ("learn golang" beside "protein powder", up 91350%). Drop a query that shares
    no word with the seed AND grew at breakout scale; keep everything else."""
    if growth < BREAKOUT_VALUE:
        return True
    words = lambda text: {w for w in text.lower().replace("-", " ").split() if len(w) >= 3}  # noqa: E731
    return bool(words(seed) & words(query))


class GoogleTrendsConnector:
    def __init__(self) -> None:
        if not settings.google_trends_connector_enabled:
            raise RuntimeError(
                "Google Trends connector is disabled (google_trends_connector_enabled=False) — "
                "a deliberate ToS-exposure decision the operator makes explicitly, not a bug."
            )
        from pytrends.request import TrendReq

        self._client = TrendReq(hl="en-US", tz=360, retries=2, backoff_factor=5)

    async def fetch_signals(self) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals-shaped dicts, keywords that
        failed). A failed keyword contributes nothing rather than a
        fabricated placeholder row."""
        today = datetime.now(timezone.utc).date()
        items: list[dict] = []
        failed: list[str] = []

        for i, keyword in enumerate(_seeds()):
            if i > 0:
                await asyncio.sleep(REQUEST_DELAY_SECONDS)
            try:
                items.extend(await asyncio.to_thread(self._fetch_keyword, keyword, today))
            except Exception:  # noqa: BLE001 — one keyword's failure isolated
                failed.append(keyword)

        return items, failed

    def _fetch_keyword(self, keyword: str, today: date) -> list[dict]:
        results: list[dict] = []
        self._client.build_payload([keyword], timeframe="now 7-d", geo="US")

        interest_df = self._client.interest_over_time()
        if not interest_df.empty:
            latest = int(interest_df[keyword].iloc[-1])
            results.append(
                {
                    "source": SOURCE_NAME,
                    "external_id": f"interest-{keyword}-{today.isoformat()}",
                    "raw_text": f"Search interest in \"{keyword}\" is at {latest}/100 relative to its own "
                    f"trailing 7 days (Google Trends, US).",
                    "engagement": latest * INTEREST_ENGAGEMENT_SCALE,
                    "query": keyword,
                    "metrics": {"interest": latest},
                    "collector": "pytrends",
                }
            )

        related = self._client.related_queries().get(keyword, {})
        rising = related.get("rising")
        if rising is not None:
            for _, row in rising.head(RISING_PER_KEYWORD).iterrows():
                query_text = str(row["query"])
                raw_value = row["value"]
                growth = BREAKOUT_VALUE if str(raw_value).strip().lower() == "breakout" else int(raw_value)
                if not _is_plausible_rising(keyword, query_text, growth):
                    continue
                results.append(
                    {
                        "source": SOURCE_NAME,
                        "external_id": f"rising-{keyword}-{query_text}-{today.isoformat()}",
                        "raw_text": f"\"{query_text}\" is a rising search query related to \"{keyword}\" "
                        f"(Google Trends, US) — up {growth}% relative to the prior period.",
                        "engagement": growth,
                        "query": keyword,
                        "metrics": {"growth_pct": growth},
                        "collector": "pytrends",
                    }
                )
        return results
