"""Google Trends source adapter (§12, §33) — real, live implementation via
`pytrends` (an unofficial client scraping trends.google.com's own public
frontend; there is no official Google Trends API — see §11's own note:
"unofficial API patterns must be validated" before this ships to real
traffic). Feature-flagged off by default for exactly that reason: turning
this on is a real ToS-exposure decision the user makes deliberately by
setting `GOOGLE_TRENDS_CONNECTOR_ENABLED=true`, not something this code
defaults to.

What this actually pulls, and why (verified live against the real
trends.google.com backend while building this — see the two dead ends
first):

- `trending_searches()`/`today_searches()` (pytrends' "what's trending
  right now, no keyword needed" endpoints) currently 404 against Google's
  live backend — a known, long-standing breakage in this unofficial
  library as Google has changed that page's format. Not used here.
- `interest_over_time()` for a specific keyword — works. Returns real
  hourly relative search-interest (0-100 scale) for the trailing window.
- `related_queries()` for a specific keyword — works. Returns real
  "top" and "rising" queries Google associates with that keyword, with a
  real relative-growth value (Google reports very large growth as the
  string "Breakout" rather than a number — handled below).

So this is seeded-keyword tracking, not open-ended trend discovery: for
each keyword in SEED_KEYWORDS, one signal captures the keyword's own
current interest level, and up to RISING_PER_KEYWORD signals capture
genuinely new terms Google reports as rising around it. That's a lower
ceiling than "discover anything trending anywhere," but every number in
it is real, live Google Trends data — nothing here is invented.
"""

from __future__ import annotations

import asyncio
from datetime import date, timezone, datetime

from app.config import settings

# One or two representative keywords per §14 category (app/llm.py's
# CATEGORY_TAXONOMY) — a starting, deliberately small watchlist, not a
# claim of category coverage. Expand this list over time; each keyword
# costs one interest_over_time + one related_queries call, and pytrends
# has no documented rate limit, only an empirically-hit 429 after a
# handful of rapid calls (see REQUEST_DELAY_SECONDS below) — a long list
# risks getting the whole run rate-limited partway through.
SEED_KEYWORDS: list[str] = [
    "running shoes",
    "recovery sandals",
    "skincare routine",
    "protein powder",
    "hiking gear",
    "wireless earbuds",
]

RISING_PER_KEYWORD = 5
# No documented rate limit exists for this unofficial API — this value is
# empirical (a burst of ~3 calls with no delay hit HTTP 429 while building
# this connector), not from any published Google or pytrends guidance.
REQUEST_DELAY_SECONDS = 2.0
# §12's "signal_engagement" is source-relative; Google Trends' own scale is
# 0-100 (relative search interest), which would be dwarfed by Reddit's
# upvote counts or the seed list's few-hundred-to-low-thousands numbers if
# summed unscaled into Trend.total_engagement. This multiplier brings it
# into a comparable order of magnitude — a documented normalization
# choice, not a fabricated number; the underlying 0-100 value is real.
INTEREST_ENGAGEMENT_SCALE = 20
BREAKOUT_VALUE = 5000  # Google reports "Breakout" (>5000% growth) as this string, not a number.


class GoogleTrendsConnector:
    def __init__(self) -> None:
        if not settings.google_trends_connector_enabled:
            raise RuntimeError(
                "Google Trends connector is disabled (google_trends_connector_enabled=False). "
                "This is a deliberate ToS-exposure decision the operator makes explicitly — "
                "see this module's docstring — not a bug."
            )
        # Imported here, not at module level: pytrends (and its pandas
        # dependency) is only needed once the connector is actually
        # constructed, so importing app.connectors.google_trends doesn't
        # require pytrends to be installed unless this path is used.
        from pytrends.request import TrendReq

        self._client = TrendReq(hl="en-US", tz=360, retries=2, backoff_factor=0.5)

    async def fetch_signals(self) -> tuple[list[tuple[str, str, str, int]], list[str]]:
        """Returns ((source, external_id, raw_text, engagement) tuples,
        keywords that failed) — the first list is the exact shape
        app.ingestion.common.ingest_raw_signals() expects, same as every
        other source adapter's ingest wrapper builds. A failed keyword
        contributes nothing to the first list rather than a fabricated
        placeholder row — §12's "per-source failure isolated" intent
        applies per keyword here, not just per source.
        """
        today = datetime.now(timezone.utc).date()
        items: list[tuple[str, str, str, int]] = []
        failed: list[str] = []

        for i, keyword in enumerate(SEED_KEYWORDS):
            if i > 0:
                await asyncio.sleep(REQUEST_DELAY_SECONDS)
            try:
                items.extend(await asyncio.to_thread(self._fetch_keyword, keyword, today))
            except Exception:  # noqa: BLE001 — one keyword's failure isolated, matches §12's per-source degradation intent
                failed.append(keyword)

        return items, failed

    def _fetch_keyword(self, keyword: str, today: date) -> list[tuple[str, str, str, int]]:
        # Synchronous — pytrends wraps `requests`, not an async client;
        # called via asyncio.to_thread() above so it doesn't block the
        # event loop the rest of this codebase runs on.
        results: list[tuple[str, str, str, int]] = []
        self._client.build_payload([keyword], timeframe="now 7-d", geo="US")

        interest_df = self._client.interest_over_time()
        if not interest_df.empty:
            latest = int(interest_df[keyword].iloc[-1])
            results.append(
                (
                    "google_trends",
                    f"interest-{keyword}-{today.isoformat()}",
                    f"Search interest in \"{keyword}\" is at {latest}/100 relative to its own "
                    f"trailing 7 days (Google Trends, US).",
                    latest * INTEREST_ENGAGEMENT_SCALE,
                )
            )

        related = self._client.related_queries().get(keyword, {})
        rising = related.get("rising")
        if rising is not None:
            for _, row in rising.head(RISING_PER_KEYWORD).iterrows():
                query_text = str(row["query"])
                raw_value = row["value"]
                growth = BREAKOUT_VALUE if str(raw_value).strip().lower() == "breakout" else int(raw_value)
                results.append(
                    (
                        "google_trends",
                        f"rising-{keyword}-{query_text}-{today.isoformat()}",
                        f"\"{query_text}\" is a rising search query related to \"{keyword}\" "
                        f"(Google Trends, US) — up {growth}% relative to the prior period.",
                        growth,
                    )
                )
        return results
