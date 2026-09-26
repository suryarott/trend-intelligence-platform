"""Apify-backed social platform adapters — **Tier 2, vendor-mediated
scraping** for Reddit, Instagram, TikTok, X, Facebook, YouTube, Pinterest,
Threads and Snapchat, via public Apify Store Actors called through
Apify's `run-sync-get-dataset-items` REST endpoint.

Built at the user's explicit request (2026-09-26) after most official
social APIs proved unavailable to this project (Reddit's rejected
outright, TikTok/Instagram/X/Snapchat have no free/approvable read API
for this use case). Read docs/DATA_ACQUISITION_TIERS.md before enabling:
this is the same risk category — a vendor scraping platforms on our
behalf — this codebase removed amazon.py/tiktok.py over on 2026-09-09.
The user was walked through that precedent and chose to proceed.

What IS verified, per Actor, against each Actor's own Apify Store page
and Apify's API reference before writing this (not guessed): Actor ID,
input field names, output field names, pay-per-result pricing (no
monthly rentals — a $35/mo Pinterest Actor was passed over on cost), and
that each works logged-out (the doc's rules 1 and 4 — no login walls, no
session cookies — hold for every Actor below). What is NOT verified: a
real run against a funded account. None exists in this environment yet;
the first real run is the actual verification, as with every connector
here built against docs rather than a sandbox.

Two platforms can't do keyword/trend discovery logged-out at all, only
fixed-account monitoring: Facebook (public page URLs only) and Snapchat
(public usernames only). Facebook ships with a small seed list of real,
large public brand pages — brand signal, not open trend discovery.
Snapchat ships with NO seeds and is skipped until an operator adds real
creator usernames (APIFY_SNAPCHAT_PROFILES): inventing plausible-looking
usernames would be fabricated config, and its best Actor has ~4 monthly
users, the thinnest dependency here.

Replaces apify_reddit.py (2026-09-26, same day) — Reddit folded in as
one platform among many; its SOURCE_NAME (`apify_reddit`) is unchanged.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Callable

import httpx

from app.config import settings
from app.connectors.keyword_planner import SEED_KEYWORDS
from app.connectors.reddit import SEED_SUBREDDITS
from app.quota import try_reserve

# Apify's path segment is `owner~name`, not the `owner/name` slug the
# Store displays — a literal slash would split the URL path and 404.
API_URL_TEMPLATE = "https://api.apify.com/v2/acts/{actor_path}/run-sync-get-dataset-items"
# One shared daily budget across every platform, so enabling more
# platforms can't silently multiply spend past what the operator set.
BUDGET_KEY = "apify"
# Apify's sync endpoint returns 408 past 300s; slightly longer here so
# that 408 (with its message) is what we see, not a bare client timeout.
RUN_TIMEOUT_SECONDS = 310.0
# The doc's rules 2 and 5 (factual extraction, transform don't
# reproduce): post bodies are creative text, so only a short snippet is
# stored — same ~200-char scale as scraping/run.py's _article_to_signal.
SNIPPET_CHARS = 200


def _snippet(text: str | None) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= SNIPPET_CHARS else text[: SNIPPET_CHARS - 1].rstrip() + "…"


def _sum(*values) -> int:
    return sum(int(v or 0) for v in values)


def _per_seed(cap: int, seeds: list[str]) -> int:
    return max(1, cap // max(len(seeds), 1))


def _csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


# (item id, raw_text, engagement) or None to drop the item.
Parsed = tuple[str, str, int] | None


@dataclass(frozen=True)
class Platform:
    key: str
    source: str
    actor_id: str
    seeds: Callable[[], list[str]]
    # (seeds, item cap) -> one Actor input per run. Most platforms take
    # every seed in one run; Threads' Actor takes a single query per run.
    build_runs: Callable[[list[str], int], list[dict]]
    parse: Callable[[dict], Parsed]
    # Some Actors refuse or bill a minimum per run (X: 50 tweets).
    min_items: int = 1


def _parse_reddit(item: dict) -> Parsed:
    if item.get("dataType") != "post" or not item.get("id") or not item.get("title"):
        return None
    community = item.get("communityName") or "r/unknown"  # already "r/<name>"-shaped
    return item["id"], f"{community}: {_snippet(item['title'])}", _sum(item.get("upVotes"), item.get("numberOfComments"))


def _parse_instagram(item: dict) -> Parsed:
    if not item.get("id") or not item.get("caption"):
        return None
    return item["id"], f"Instagram post: {_snippet(item['caption'])}", _sum(item.get("likesCount"), item.get("commentsCount"))


def _parse_tiktok(item: dict) -> Parsed:
    if not item.get("id") or not item.get("text"):
        return None
    # Interactions only — playCount is views, orders of magnitude larger,
    # and would drown every other platform's engagement numbers.
    engagement = _sum(item.get("diggCount"), item.get("commentCount"), item.get("shareCount"))
    return item["id"], f"TikTok: {_snippet(item['text'])}", engagement


def _parse_x(item: dict) -> Parsed:
    if not item.get("id") or not item.get("text"):
        return None
    engagement = _sum(item.get("likeCount"), item.get("retweetCount"), item.get("replyCount"))
    return item["id"], f"X post: {_snippet(item['text'])}", engagement


def _parse_facebook(item: dict) -> Parsed:
    if not item.get("postId") or not item.get("text"):
        return None
    page = item.get("pageName") or "unknown page"
    engagement = _sum(item.get("likes"), item.get("comments"), item.get("shares"))
    return item["postId"], f"Facebook ({page}): {_snippet(item['text'])}", engagement


def _parse_youtube(item: dict) -> Parsed:
    if not item.get("id") or not item.get("title"):
        return None
    channel = item.get("channelName") or "unknown channel"
    return item["id"], f"YouTube ({channel}): {_snippet(item['title'])}", _sum(item.get("likes"), item.get("commentsCount"))


def _parse_pinterest(item: dict) -> Parsed:
    text = item.get("title") or item.get("description")
    if not item.get("id") or not text:
        return None
    return item["id"], f"Pinterest pin: {_snippet(text)}", _sum(item.get("repin_count"))


def _parse_threads(item: dict) -> Parsed:
    if not item.get("post_id") or not item.get("text"):
        return None
    engagement = _sum(item.get("like_count"), item.get("reply_count"), item.get("repost_count"))
    return item["post_id"], f"Threads post: {_snippet(item['text'])}", engagement


def _parse_snapchat(item: dict) -> Parsed:
    if not item.get("videoId") or not item.get("caption"):
        return None
    username = (item.get("creator") or {}).get("username") or "unknown"
    stats = item.get("engagement") or {}
    return item["videoId"], f"Snapchat Spotlight (@{username}): {_snippet(item['caption'])}", _sum(stats.get("shares"), stats.get("comments"))


def _hashtags() -> list[str]:
    return [keyword.replace(" ", "").lower() for keyword in SEED_KEYWORDS]


PLATFORMS: dict[str, Platform] = {
    p.key: p
    for p in (
        Platform(
            key="reddit",
            source="apify_reddit",
            actor_id="trudax/reddit-scraper-lite",
            seeds=lambda: SEED_SUBREDDITS,
            build_runs=lambda seeds, cap: [
                {
                    "startUrls": [{"url": f"https://www.reddit.com/r/{name}/"} for name in seeds],
                    "maxItems": cap,
                    "sort": "hot",
                    "proxy": {"useApifyProxy": True},
                }
            ],
            parse=_parse_reddit,
        ),
        Platform(
            key="instagram",
            source="apify_instagram",
            actor_id="apify/instagram-hashtag-scraper",
            seeds=_hashtags,
            build_runs=lambda seeds, cap: [{"hashtags": seeds, "resultsType": "posts", "resultsLimit": _per_seed(cap, seeds)}],
            parse=_parse_instagram,
        ),
        Platform(
            key="tiktok",
            source="apify_tiktok",
            actor_id="clockworks/tiktok-scraper",
            seeds=lambda: SEED_KEYWORDS,
            build_runs=lambda seeds, cap: [{"searchQueries": seeds, "resultsPerPage": _per_seed(cap, seeds)}],
            parse=_parse_tiktok,
        ),
        Platform(
            key="x",
            source="apify_x",
            actor_id="apidojo/tweet-scraper",
            seeds=lambda: SEED_KEYWORDS,
            build_runs=lambda seeds, cap: [{"searchTerms": seeds, "maxItems": cap, "sort": "Top", "tweetLanguage": "en"}],
            parse=_parse_x,
            min_items=50,
        ),
        Platform(
            key="facebook",
            source="apify_facebook",
            actor_id="apify/facebook-posts-scraper",
            seeds=lambda: _csv(settings.apify_facebook_pages),
            build_runs=lambda seeds, cap: [
                {
                    "startUrls": [{"url": f"https://www.facebook.com/{page}/"} for page in seeds],
                    "resultsLimit": _per_seed(cap, seeds),
                }
            ],
            parse=_parse_facebook,
        ),
        Platform(
            key="youtube",
            source="apify_youtube",
            actor_id="streamers/youtube-scraper",
            seeds=lambda: SEED_KEYWORDS,
            build_runs=lambda seeds, cap: [
                {"searchQueries": seeds, "maxResults": _per_seed(cap, seeds), "maxResultsShorts": 0, "maxResultStreams": 0}
            ],
            parse=_parse_youtube,
        ),
        Platform(
            key="pinterest",
            source="apify_pinterest",
            actor_id="bovi/pinterest-scraper",
            seeds=lambda: SEED_KEYWORDS,
            build_runs=lambda seeds, cap: [{"keywords": seeds, "maxItems": cap}],
            parse=_parse_pinterest,
        ),
        Platform(
            key="threads",
            source="apify_threads",
            actor_id="themineworks/threads-scraper",
            seeds=lambda: SEED_KEYWORDS,
            build_runs=lambda seeds, cap: [
                {"mode": "search", "searchQuery": query, "maxPosts": _per_seed(cap, seeds), "resultType": "top"}
                for query in seeds
            ],
            parse=_parse_threads,
        ),
        Platform(
            key="snapchat",
            source="apify_snapchat",
            actor_id="maximedupre/snapchat-user-spotlight-scraper",
            seeds=lambda: _csv(settings.apify_snapchat_profiles),
            build_runs=lambda seeds, cap: [{"profiles": seeds, "maxVideosPerProfile": _per_seed(cap, seeds)}],
            parse=_parse_snapchat,
        ),
    )
}


class ApifyRunError(Exception):
    pass


async def _call_actor(client: httpx.AsyncClient, actor_id: str, run_input: dict) -> list[dict]:
    response = await client.post(API_URL_TEMPLATE.format(actor_path=actor_id.replace("/", "~")), json=run_input)
    if response.status_code >= 400:
        # Apify returns a structured {error: {type, message}} body on 4xx —
        # read it rather than surfacing only a bare status code.
        try:
            detail = (response.json().get("error") or {}).get("message") or response.text
        except ValueError:
            detail = response.text
        raise ApifyRunError(f"Apify {response.status_code}: {detail}")
    items = response.json()
    if not isinstance(items, list):
        raise ApifyRunError(f"Apify returned {type(items).__name__}, expected a dataset item list")
    return items


class ApifySocialConnector:
    def __init__(self) -> None:
        if not settings.apify_connector_enabled:
            raise RuntimeError(
                "Apify social connector is disabled (apify_connector_enabled=False) — a deliberate "
                "Tier 2 vendor-scraping decision, not a bug. Read docs/DATA_ACQUISITION_TIERS.md first."
            )
        if not settings.apify_api_token:
            raise RuntimeError(
                "apify_connector_enabled=True but apify_api_token is not set — get one from "
                "https://console.apify.com/settings/integrations."
            )
        keys = _csv(settings.apify_platforms)
        unknown = [key for key in keys if key not in PLATFORMS]
        if unknown:
            raise RuntimeError(f"Unknown apify_platforms {unknown} — valid: {sorted(PLATFORMS)}")
        self.platforms = [PLATFORMS[key] for key in keys]

    async def fetch_all(self) -> dict[str, tuple[list[dict], list[str]]]:
        """{source: (staged_raw_signals rows, failure messages)} — one
        platform's failure never affects another's, same isolation as
        every other connector here."""
        # Apify's free plan allows 5 concurrent Actor runs; exceeding the
        # account's limit fails runs rather than queueing them.
        semaphore = asyncio.Semaphore(settings.apify_max_concurrent_runs)
        headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
        async with httpx.AsyncClient(timeout=RUN_TIMEOUT_SECONDS, headers=headers) as client:
            results = await asyncio.gather(*(self._fetch_platform(client, semaphore, p) for p in self.platforms))
        return {platform.source: result for platform, result in zip(self.platforms, results)}

    async def _fetch_platform(
        self, client: httpx.AsyncClient, semaphore: asyncio.Semaphore, platform: Platform
    ) -> tuple[list[dict], list[str]]:
        seeds = platform.seeds()
        if not seeds:
            return [], ["no seeds configured"]

        cap = max(settings.apify_max_items_per_platform, platform.min_items)
        # Reserved before any call, sized to the worst case (every
        # requested item billed) — Apify's sync endpoint doesn't return
        # per-run cost, so bounding requests is the only guard available.
        # Costs differ across platforms on the shared key; quota.py's TTL
        # check (count == cost) still only fires on a fresh key.
        if not await try_reserve(BUDGET_KEY, settings.apify_daily_item_budget, period="day", cost=cap):
            return [], ["daily Apify item budget exhausted"]

        signals: list[dict] = []
        failed: list[str] = []
        for run_input in platform.build_runs(seeds, cap):
            try:
                async with semaphore:
                    items = await _call_actor(client, platform.actor_id, run_input)
            except Exception as exc:  # noqa: BLE001 — one run's failure isolated from the platform's other runs
                failed.append(str(exc) or type(exc).__name__)
                continue
            for item in items:
                if (parsed := platform.parse(item)) is None:
                    continue
                item_id, raw_text, engagement = parsed
                signals.append(
                    {
                        "source": platform.source,
                        "external_id": f"{platform.source}-{item_id}",
                        "raw_text": raw_text,
                        "engagement": engagement,
                    }
                )
        return signals, failed
