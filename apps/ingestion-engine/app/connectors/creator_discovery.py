"""Finding the e-commerce creators worth tracking: the people who post the shopping hashtags and searches (#tiktokmademebuyit,
#amazonfinds, "amazon finds" ...) on TikTok, Instagram and YouTube, ranked so that creators who SELL come first.

No list of "the top 100 product creators" exists to copy (web research 2026-10-14 found agency listicles naming a handful, e.g. Teresa
Caruso, Simply Sal Finds, Best Home Gadgets, with conflicting numbers), so the list is built from the posts themselves:

  1. read the newest posts of each shopping hashtag or search, per platform (Apify; prices measured 2026-10-14 on the Starter plan:
     TikTok $0.003 a post, Instagram $0.0023 a post and $0.0023 a profile, YouTube $0.003 a video). Pinterest was tried and dropped (owner,
     2026-10-14): pin searches return tiny accounts, none with 10k followers;
  2. one candidate per account, with its audience and the selling signals found in its bio, links and posts;
  3. keep accounts with at least one selling signal and MIN_FOLLOWERS, largest audience first, up to TOP_PER_PLATFORM per platform.

Selling signals are evidence, each named on the candidate: an Amazon storefront or affiliate link (amazon.com/shop, amzn.to, amzlink.to,
urlgeni.us/amzn, ShopMy, LTK), a link-in-bio page, shopping words in the bio ("Amazon finds", "storefront", "code"), a post carrying a
TikTok Shop product, or a paid partnership. Instagram hashtag posts carry no audience size, so the most frequent posters' profiles are read
in a second, capped step, together with SEED_INSTAGRAM (names from the web research). Candidates are saved as `pending` in
tracked_creators (migration 0071); an admin approves them in Admin -> Creators before anything is tracked weekly.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

MIN_FOLLOWERS = 10_000
PLATFORMS = ("TikTok", "Instagram", "YouTube")
TOP_PER_PLATFORM = 100

TIKTOK_HASHTAGS = ["tiktokmademebuyit", "tiktokshopfinds", "amazonfinds", "founditonamazon", "amazonmusthaves", "amazonhomefinds", "giftideas", "productreview"]
INSTAGRAM_HASHTAGS = ["amazonfinds", "founditonamazon", "amazonmusthaves", "amazonhome", "amazoninfluencer", "ltkhome", "tiktokmademebuyit", "productreview"]
SEED_INSTAGRAM = ["teresalaucar", "simplysalfinds", "best_home_gadgets"]  # named by several 2026 agency lists
YOUTUBE_SEARCHES = ["amazon finds must haves", "tiktok made me buy it", "amazon home finds", "amazon gadgets review", "temu vs amazon haul",
                    "best amazon products", "amazon kitchen finds", "amazon favorites haul"]

_STORE_LINK = re.compile(r"amazon\.com/shop/|amzn\.to/|amzlink\.to/|urlgeni\.us/(?:amzn|amazon)|shopmy\.us|liketoknow\.it|ltk\.app|shopltk\.com", re.I)
_BIO_PAGE = re.compile(r"linktr\.ee|stan\.store|beacons\.ai|bio\.site|lnk\.bio|campsite\.bio", re.I)
_SHOP_WORDS = re.compile(r"amazon\s*(?:finds|storefront|influencer|must\s*haves?|favorites)|storefront|\bltk\b|shop my|tiktok\s*shop|\bcode\b|affiliate|\bfinds\b|\bhaul\b", re.I)


@dataclass
class Candidate:
    platform: str
    handle: str
    name: str
    followers: int | None
    profile_url: str
    bio: str = ""
    selling: set[str] = field(default_factory=set)
    posts_seen: int = 0
    best_post_url: str | None = None
    best_post_views: int | None = None
    found_by: set[str] = field(default_factory=set)  # the hashtags or searches it posted under


def _int(value) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def selling_signals(bio: str = "", links: list[str] = ()) -> set[str]:
    found = set()
    text = " ".join([bio or "", *links])
    if _STORE_LINK.search(text):
        found.add("storefront or affiliate link")
    if _BIO_PAGE.search(text):
        found.add("link-in-bio page")
    if _SHOP_WORDS.search(bio or ""):
        found.add("shopping words in bio")
    return found


def _merge(pool: dict[tuple[str, str], Candidate], c: Candidate, views: int | None, post_url: str | None, query: str | None) -> None:
    key = (c.platform, c.handle.lower())
    have = pool.setdefault(key, c)
    if have is not c:
        have.selling |= c.selling
        have.followers = max(have.followers or 0, c.followers or 0) or None
        have.bio = have.bio or c.bio
    have.posts_seen += 1
    if query:
        have.found_by.add(query)
    if views is not None and (have.best_post_views is None or views > have.best_post_views):
        have.best_post_views, have.best_post_url = views, post_url


def from_tiktok(items: list[dict], pool: dict) -> None:
    for item in items:
        meta = item.get("authorMeta") or {}
        handle = meta.get("name")
        if not handle or meta.get("privateAccount"):
            continue
        bio = meta.get("signature") or ""
        signals = selling_signals(bio, [meta.get("bioLink") or ""])
        if item.get("hasTikTokShopProduct"):
            signals.add("TikTok Shop product in a post")
        c = Candidate("TikTok", handle, meta.get("nickName") or handle, _int(meta.get("fans")), f"https://www.tiktok.com/@{handle}", bio, signals)
        _merge(pool, c, _int(item.get("playCount")), item.get("webVideoUrl"), item.get("searchHashtag", {}).get("name") if isinstance(item.get("searchHashtag"), dict) else item.get("input"))


def from_instagram(posts: list[dict], profiles: list[dict], pool: dict) -> None:
    by_name = {(p.get("username") or "").lower(): p for p in profiles}
    for post in posts:
        handle = post.get("ownerUsername")
        if not handle:
            continue
        profile = by_name.get(handle.lower(), {})
        bio = profile.get("biography") or ""
        signals = selling_signals(bio, [profile.get("externalUrl") or "", *[str(u) for u in profile.get("externalUrls") or []]])
        if post.get("paidPartnership"):
            signals.add("paid partnership post")
        c = Candidate("Instagram", handle, profile.get("fullName") or post.get("ownerFullName") or handle, _int(profile.get("followersCount")),
                      f"https://www.instagram.com/{handle}/", bio, signals)
        _merge(pool, c, _int(post.get("videoViewCount") or post.get("likesCount")), post.get("url"), (post.get("inputUrl") or "").rstrip("/").rsplit("/", 1)[-1] or None)


def from_youtube(items: list[dict], pool: dict) -> None:
    for item in items:
        name, url = item.get("channelName"), item.get("channelUrl")
        if not name or not url:
            continue
        links = [(link.get("url") if isinstance(link, dict) else str(link)) or "" for link in item.get("descriptionLinks") or []]
        signals = selling_signals("", links)
        if any(_STORE_LINK.search(link) for link in links):
            signals.add("affiliate links in video descriptions")
            signals.discard("storefront or affiliate link")
        if item.get("isPaidContent"):
            signals.add("paid promotion video")
        handle = item.get("channelUsername") or url.rstrip("/").rsplit("/", 1)[-1].lstrip("@")
        c = Candidate("YouTube", handle, name, _int(item.get("numberOfSubscribers")), url, "", signals)
        _merge(pool, c, _int(item.get("viewCount")), item.get("url"), item.get("input"))


def frequent_instagram_owners(posts: list[dict], limit: int) -> list[str]:
    """The accounts posting most often under the shopping hashtags, then the most liked: whose profiles are worth paying to read."""
    counts: dict[str, int] = {}
    likes: dict[str, int] = {}
    for post in posts:
        if handle := post.get("ownerUsername"):
            counts[handle] = counts.get(handle, 0) + 1
            likes[handle] = max(likes.get(handle, 0), _int(post.get("likesCount")) or 0)
    return sorted(counts, key=lambda h: (-counts[h], -likes[h], h))[:limit]


def rank(pool: dict[tuple[str, str], Candidate], platform: str, top: int = TOP_PER_PLATFORM) -> list[Candidate]:
    """Accounts with at least one selling signal and MIN_FOLLOWERS, largest audience first."""
    kept = [c for c in pool.values() if c.platform == platform and c.selling and (c.followers or 0) >= MIN_FOLLOWERS]
    return sorted(kept, key=lambda c: (-(c.followers or 0), c.handle.lower()))[:top]


CSV_COLUMNS = ("platform", "rank", "handle", "name", "followers", "selling_signals", "posts_seen", "found_by", "profile_url", "best_post_url", "best_post_views", "bio")


def to_csv(ranked: list[Candidate]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    position: dict[str, int] = {}
    for c in ranked:
        position[c.platform] = position.get(c.platform, 0) + 1
        bio = " ".join(c.bio.split())
        writer.writerow([c.platform, position[c.platform], c.handle, c.name, c.followers, "; ".join(sorted(c.selling)), c.posts_seen,
                         "; ".join(sorted(c.found_by)), c.profile_url, c.best_post_url, c.best_post_views, ("'" + bio) if bio[:1] in "=+-@" else bio])
    return out.getvalue()


# --- the paid run: one Apify run per platform (plus Instagram profiles), each with its own item and dollar ceiling ---------------------

TIKTOK_PER_HASHTAG, INSTAGRAM_PER_HASHTAG, YOUTUBE_PER_SEARCH = 100, 60, 40
INSTAGRAM_PROFILES = 300
# (Actor, dollar ceiling). Expected spend at the 2026-10-14 prices: TikTok $2.40, Instagram $1.80, YouTube $0.96 (~$5.20).
ACTORS = {
    "tiktok": ("clockworks/tiktok-scraper", 3.0),
    "instagram": ("apify/instagram-hashtag-scraper", 1.5),
    "instagram_profiles": ("apify/instagram-profile-scraper", 0.8),
    "youtube": ("streamers/youtube-scraper", 1.5),
}


async def discover() -> tuple[list[Candidate], float, list[str]]:
    """Run the discovery once: the ranked candidates of every platform, the dollars the runs report, and what failed."""
    import httpx

    from app.config import settings
    from app.connectors.apify_social import POLL_WAIT_SECONDS, _run_actor, check_monthly_budget

    pool: dict[tuple[str, str], Candidate] = {}
    failed: list[str] = []
    cost = 0.0
    headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
    async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
        await check_monthly_budget(client)

        async def run(key: str, run_input: dict, max_items: int) -> list[dict]:
            nonlocal cost
            actor, ceiling = ACTORS[key]
            try:
                outcome = await _run_actor(client, actor, run_input, max_items, max_charge_usd=ceiling)
            except Exception as exc:  # noqa: BLE001 — one platform's failure does not lose the others
                failed.append(f"{key}: {type(exc).__name__}: {exc}")
                return []
            cost += outcome.cost_usd or 0.0
            if outcome.problem:
                failed.append(f"{key}: {outcome.problem}")
            return outcome.items

        from_tiktok(await run("tiktok", {"hashtags": TIKTOK_HASHTAGS, "resultsPerPage": TIKTOK_PER_HASHTAG, "shouldDownloadVideos": False,
                                         "shouldDownloadCovers": False}, len(TIKTOK_HASHTAGS) * TIKTOK_PER_HASHTAG), pool)
        posts = await run("instagram", {"hashtags": INSTAGRAM_HASHTAGS, "resultsLimit": INSTAGRAM_PER_HASHTAG}, len(INSTAGRAM_HASHTAGS) * INSTAGRAM_PER_HASHTAG)
        owners = list(dict.fromkeys(SEED_INSTAGRAM + frequent_instagram_owners(posts, INSTAGRAM_PROFILES)))
        profiles = await run("instagram_profiles", {"usernames": owners}, len(owners)) if owners else []
        from_instagram(posts + [{"ownerUsername": h} for h in SEED_INSTAGRAM], profiles, pool)  # a seed counts even without a hashtag post
        from_youtube(await run("youtube", {"searchQueries": YOUTUBE_SEARCHES, "maxResults": YOUTUBE_PER_SEARCH}, len(YOUTUBE_SEARCHES) * YOUTUBE_PER_SEARCH), pool)
    ranked = [c for platform in PLATFORMS for c in rank(pool, platform)]
    return ranked, round(cost, 4), failed


def as_rows(ranked: list[Candidate]) -> list[dict]:
    """The candidates as tracked_creators rows (db.save_creator_candidates)."""
    return [{"platform": c.platform, "handle": c.handle, "name": c.name, "followers": c.followers, "profile_url": c.profile_url,
             "selling_signals": sorted(c.selling)} for c in ranked]


if __name__ == "__main__":  # python -m app.connectors.creator_discovery > creators.csv  (paid: about $5.20; prints the cost to stderr)
    import asyncio
    import sys

    from app.db import save_creator_candidates

    ranked, spent, problems = asyncio.run(discover())
    sys.stdout.write(to_csv(ranked))
    print(f"new pending creators {asyncio.run(save_creator_candidates(as_rows(ranked)))}", file=sys.stderr)
    sys.stderr.write(f"candidates {len(ranked)}, reported cost ${spent}, failed {problems}\n")
