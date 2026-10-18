"""Weekly: the newest posts of every approved e-commerce creator (tracked_creators, migration 0071), into raw_signals, so the market upside
score can count which products tracked creators push (apps/api app/upside.py, virality part).

One Apify run per platform for the creators that are due (never read, or read `creator_tracking_refresh_days` ago), POSTS_PER_CREATOR
posts each, with a dollar ceiling per run. Prices measured 2026-10-14 on the Starter plan: TikTok $0.003 a post (clockworks/tiktok-scraper,
profile mode), Instagram $0.0023 a reel (apify/instagram-reel-scraper), YouTube $0.001 a video (streamers/youtube-channel-scraper): about
$0.75 a platform for 100 creators x 3 posts, roughly $2 a week for all three (the owner chose weekly).

Each post is stored like the other social posts (the same parsers, so the same text and metrics), with `query` = the creator's handle,
query_set_version = QUERY_SET_VERSION and the creator in metrics, and its own external_id prefix so a creator's post never replaces (or is
replaced by) the same post found by a phrase search. A creator is marked read when its platform's run finished, posts or not, so a deleted
or private account is not paid for again every day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.config import MARKET
from app.connectors.apify_social import _parse_instagram, _parse_tiktok, _parse_youtube

QUERY_SET_VERSION = "creator-tracking-2026-10-14"
POSTS_PER_CREATOR = 3
ACTORS = {  # platform -> (Actor, raw_signals source, dollar ceiling per run)
    "TikTok": ("clockworks/tiktok-scraper", "apify_tiktok", 1.5),
    "Instagram": ("apify/instagram-reel-scraper", "apify_instagram", 1.5),
    "YouTube": ("streamers/youtube-channel-scraper", "apify_youtube", 0.6),
}
if not MARKET.tiktok:
    del ACTORS["TikTok"]
_PARSERS = {"TikTok": _parse_tiktok, "Instagram": _parse_instagram, "YouTube": _parse_youtube}


@dataclass
class TrackingResult:
    signals: list[dict] = field(default_factory=list)
    followers: dict = field(default_factory=dict)  # creator id -> audience its posts reported
    tracked_ids: list = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def tracking_input(platform: str, creators: list[dict], posts: int = POSTS_PER_CREATOR) -> dict:
    handles = [c["handle"] for c in creators]
    if platform == "TikTok":
        return {"profiles": handles, "resultsPerPage": posts, "profileSorting": "latest", "excludePinnedPosts": True,
                "shouldDownloadVideos": False, "shouldDownloadCovers": False}
    if platform == "Instagram":
        return {"username": handles, "resultsLimit": posts, "skipPinnedPosts": True}
    return {"startUrls": [{"url": c["profile_url"]} for c in creators], "maxResults": posts}


def _owner(platform: str, item: dict) -> str:
    """Whose post this is, lower case, as tracked_creators stores the handle."""
    if platform == "TikTok":
        return str((item.get("authorMeta") or {}).get("name") or "").lower()
    if platform == "Instagram":
        return str(item.get("ownerUsername") or "").lower()
    url = str(item.get("channelUrl") or "")
    return str(item.get("channelUsername") or url.rstrip("/").rsplit("/", 1)[-1]).lstrip("@").lower()


def to_signals(platform: str, items: list[dict], creators: list[dict], run_id: str | None) -> tuple[list[dict], dict]:
    """raw_signals rows for the posts of the creators asked for (anything else the Actor returned is dropped), and the audience the posts
    reported per creator id."""
    actor, source, _ceiling = ACTORS[platform]
    by_handle = {c["handle"].lower(): c for c in creators}
    rows, followers = [], {}
    for raw in items:
        creator = by_handle.get(_owner(platform, raw))
        parsed = _PARSERS[platform](raw) if creator else None
        if parsed is None:
            continue
        metrics = dict(parsed.metrics or {})
        metrics["creator"] = creator["handle"]
        if metrics.get("followers"):
            followers[creator["id"]] = metrics["followers"]
        rows.append({
            "source": source, "external_id": f"{source}-creator-{parsed.id}", "raw_text": parsed.text, "engagement": parsed.engagement,
            "url": parsed.url, "published_at": parsed.published_at, "query": creator["handle"], "metrics": metrics, "collector": actor,
            "collector_run_id": run_id, "query_set_version": QUERY_SET_VERSION,
        })
    return rows, followers


async def track(due: dict[str, list[dict]], today: date) -> TrackingResult:
    """Read the newest posts of `due` ({platform: [creator rows with id, handle, profile_url]}). One run per platform; a platform's failure
    leaves its creators due for the next run."""
    import httpx

    from app.config import settings
    from app.connectors.apify_social import POLL_WAIT_SECONDS, _run_actor, check_monthly_budget

    result = TrackingResult()
    headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
    async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
        await check_monthly_budget(client)
        for platform, creators in due.items():
            if not creators:
                continue
            actor, _source, ceiling = ACTORS[platform]
            posts = settings.creator_tracking_posts
            try:
                outcome = await _run_actor(client, actor, tracking_input(platform, creators, posts), len(creators) * posts, max_charge_usd=ceiling)
            except Exception as exc:  # noqa: BLE001 — one platform's failure does not lose the others
                result.failed.append(f"{platform}: {type(exc).__name__}: {exc}")
                continue
            result.cost_usd += outcome.cost_usd or 0.0
            if outcome.problem:
                result.failed.append(f"{platform}: {outcome.problem}")
            rows, followers = to_signals(platform, outcome.items, creators, outcome.run_id)
            result.signals += rows
            result.followers.update(followers)
            result.tracked_ids += [c["id"] for c in creators]
    return result
