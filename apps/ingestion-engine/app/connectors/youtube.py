"""YouTube source adapter — the official YouTube Data API v3
(`videos.list?chart=mostPopular`). Tier 1 in the 3-tier data-acquisition
strategy (docs/DATA_ACQUISITION_TIERS.md): unlike amazon.py/tiktok.py,
this is Google's own sanctioned endpoint for exactly this use case, not a
vendor scraping the platform on our behalf — no ToS ambiguity to weigh.

Feature-flagged off by default, same reasoning as every other real
connector here — turning this on means the operator has their own free
Google Cloud API key (enable "YouTube Data API v3" on a project at
https://console.cloud.google.com/apis/library/youtube.googleapis.com,
no billing required for the free daily quota) and has made their own
call about it.

Free quota is 10,000 units/day per project, resetting at midnight
Pacific — a *daily* reset, unlike amazon.py's/tiktok.py's monthly one
(see app/quota.py's period="day"). `videos.list` costs 1 unit/call
regardless of how many videos come back in one page (up to 50) — so this
deliberately sticks to the mostPopular chart (one call per run) rather
than `search.list` (100 units/call, ~100 calls/day would exhaust the
whole budget). Keyword-level discovery via search.list is a natural
follow-up once real usage shows there's budget to spare, not added here
to keep this connector's first version cheap by construction — app/
quota.py's day-scoped cap is still enforced regardless, in case that
math changes later.

Live-verified 2026-09-12 against a real Google Cloud API key (US
mostPopular chart): returned 24 real trending videos with genuine
titles and view counts (e.g. 5.18M), 1 unit charged as expected. The
response shape (plain string `id`, `snippet.title`,
`statistics.viewCount`) matched Google's published video-resource
reference exactly — no surprises like etsy.py's/tiktok.py's connectors
hit on their first live runs.
"""

from __future__ import annotations

from datetime import datetime, timezone

import httpx

from app.config import settings
from app.raw_archive import archive
from app.quota import try_reserve

API_BASE = "https://www.googleapis.com/youtube/v3"
SOURCE_NAME = "youtube"

TRENDING_REGION = "US"
MAX_RESULTS = 25  # videos.list allows up to 50/call; costs the same 1 unit either way, so this is just "how many rows," not a cost lever


class YouTubeConnector:
    def __init__(self) -> None:
        if not settings.youtube_connector_enabled:
            raise RuntimeError(
                "YouTube connector is disabled (youtube_connector_enabled=False) — "
                "requires your own Google Cloud API key, a deliberate operator decision, not a bug."
            )
        if not settings.youtube_api_key:
            raise RuntimeError(
                "youtube_connector_enabled=True but youtube_api_key is not set — "
                "enable YouTube Data API v3 on a free Google Cloud project and set a key before this can call anything."
            )

    async def fetch_signals(self) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals dicts, non-empty only on total
        failure — see below). A single mostPopular call, 1 unit against
        the 10,000/day free quota (module docstring)."""
        if not await try_reserve(SOURCE_NAME, settings.youtube_daily_unit_budget, period="day"):
            return [], ["daily quota exhausted"]

        async with httpx.AsyncClient(base_url=API_BASE, timeout=20.0) as client:
            try:
                response = await client.get(
                    "/videos",
                    params={
                        "part": "snippet,statistics",
                        "chart": "mostPopular",
                        "regionCode": TRENDING_REGION,
                        "maxResults": MAX_RESULTS,
                        "key": settings.youtube_api_key,
                    },
                )
                response.raise_for_status()
                body = response.json()
                await archive("api", SOURCE_NAME, body)
                videos = body.get("items", [])
            except Exception as exc:  # noqa: BLE001 — the one call this connector makes; isolate its failure like every other connector does per-item
                return [], [str(exc)]

        signals = [signal for v in videos if (signal := _video_to_signal(v)) is not None]
        return signals, []


def _video_to_signal(video: dict) -> dict | None:
    video_id = video.get("id")
    snippet = video.get("snippet") or {}
    title = (snippet.get("title") or "").strip()
    if not video_id or not title:
        return None
    stats = video.get("statistics") or {}
    # viewCount is a real, directly comparable popularity number — same
    # "no normalization needed, the raw count is genuine" reasoning
    # tiktok.py's engagement field already documents.
    views = int(stats.get("viewCount") or 0)
    return {
        "source": SOURCE_NAME,
        "external_id": video_id,
        "raw_text": f"Trending on YouTube ({TRENDING_REGION}): \"{title}\"",
        "engagement": views,
        # Evidence (migration 0037).
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "published_at": _published(snippet.get("publishedAt")),
        "metrics": {k: int(stats[f"{k}Count"]) for k in ("view", "like", "comment") if stats.get(f"{k}Count") is not None} or None,
        "collector": "youtube-data-api",
    }


def _published(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
