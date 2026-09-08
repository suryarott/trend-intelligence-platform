"""TikTok source adapter — via omkarcloud's hosted TikTok Scraper API
(https://github.com/omkarcloud/tiktok-scraper), the social/viral
counterpart to reddit.py: what's actually circulating right now, not a
site this service could reach through app/scraping/fetch.py's tiers
(TikTok has no product-listing structure to parse and its own real
bot-detection is out of scope the same way Amazon's is — see amazon.py's
docstring).

Feature-flagged off by default, same reasoning as every other real
connector here — turning this on means the operator has their own
omkar.cloud API key and has made their own call about it.

Free tier is only 100 requests/month (as of when this was written), the
tightest budget of any connector in this service — so this deliberately
spends it on the trending-feed endpoint alone (one call per run, no
query needed) rather than per-keyword search, which would multiply calls
by however many seed terms existed. A daily run costs ~30 calls/month,
leaving real headroom for manual runs. Keyword search is a natural
follow-up once real usage shows there's budget to spare (see README) —
not added here to keep this connector's first version inside a budget
tight enough that guessing wrong is expensive. app/quota.py enforces the
actual cap regardless.

Not yet live-tested against a real API key (none exists in this
development environment) — field names below follow that repo's own
published README example exactly; the first real run is the actual
verification, same situation reddit.py's own docstring describes.
"""

from __future__ import annotations

import asyncio
import json
from urllib.request import Request, urlopen

from app.config import settings
from app.quota import try_reserve

API_BASE = "https://tiktok-scraper.omkar.cloud"
SOURCE_NAME = "tiktok"

TRENDING_MARKET = "US"
MAX_RESULTS = 20


class TikTokConnector:
    def __init__(self) -> None:
        if not settings.tiktok_connector_enabled:
            raise RuntimeError(
                "TikTok connector is disabled (tiktok_connector_enabled=False) — "
                "requires your own omkar.cloud API key, a deliberate operator decision, not a bug."
            )
        if not settings.tiktok_scraper_api_key:
            raise RuntimeError(
                "tiktok_connector_enabled=True but tiktok_scraper_api_key is not set — "
                "get a free key at https://github.com/omkarcloud/tiktok-scraper before this can call anything."
            )

    async def fetch_signals(self) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals dicts, non-empty only on total
        failure — see below). A single trending-feed call, not per-
        keyword, to stay inside a 100/month free budget (module
        docstring)."""
        if not await try_reserve(SOURCE_NAME, settings.tiktok_scraper_monthly_quota):
            return [], ["monthly quota exhausted"]

        try:
            payload = await asyncio.to_thread(
                _fetch_trending,
                settings.tiktok_scraper_api_key,
            )
            videos = payload.get("videos", [])
        except Exception as exc:  # noqa: BLE001 — the one call this connector makes; isolate its failure like every other connector does per-item
            return [], [str(exc)]

        return [_video_to_signal(v) for v in videos if _video_to_signal(v) is not None], []


def _fetch_trending(api_key: str) -> dict:
    url = (
        f"{API_BASE}/tiktok/videos/trending?market={TRENDING_MARKET}"
        f"&max_results={MAX_RESULTS}"
    )
    request = Request(url, headers={"API-Key": api_key})
    with urlopen(request, timeout=20.0) as response:  # noqa: S310 — fixed trusted API_BASE
        return json.load(response)


def _video_to_signal(video: dict) -> dict | None:
    video_id = video.get("video_id")
    if not video_id:
        return None
    stats = video.get("stats") or {}
    views = stats.get("views")
    caption = (video.get("caption") or "").strip() or "(no caption)"
    return {
        "source": SOURCE_NAME,
        "external_id": video_id,
        "raw_text": f"Trending on TikTok ({TRENDING_MARKET}): \"{caption}\"",
        # Views is a real, directly comparable popularity number — unlike
        # the web-scraping path, no normalization applied here (see
        # google_trends.py's INTEREST_ENGAGEMENT_SCALE for a case where
        # one actually was needed, because that source's own scale is
        # 0-100 rather than a real count).
        "engagement": views,
    }
