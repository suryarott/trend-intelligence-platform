"""Weekly public counters from Apify: total posts (Instagram) and total posts and views (TikTok) per
hashtag, plus TikTok's trending hashtags. One snapshot a week; the change between two snapshots is a
real growth figure, which a daily pull of top posts can never give (docs/APIFY_PROBE_2026-10.md).

Why these Actors, from the probe of 2026-10-04 ($1.09, three catalogue keywords):
  instagram-data-api/instagram-hashtag-stats    about $0.001 a hashtag, 20 in 18 s; the exact count (replaced
                                                apify/instagram-hashtag-analytics-scraper on 2026-12-08: from 2026-12-07
                                                that one answered every hashtag with 0 posts, in both markets)
  parseforge/tiktok-hashtag-analytics-scraper   $0.0063 a hashtag, about 30 s each
  webdata_labs/tiktok-hashtag-trends-scraper    $0.002 a row; the top 3 per industry, mostly seasonal tags
The TikTok Creative Center Actors by clockworks and doliz do not work (blocked / needs a login cookie).

The Instagram Actor's `postsCount` is the exact count (#dogbed 932,950 on 2026-12-08, against the old Actor's
887.23 K on 2026-11-10); its `postsCountText` is in whatever language its browser had ("37,4 млн"), so it is never
parsed. A count of 0 is no count: that is how the old Actor failed.

Same risk category as apify_social.py (vendor-mediated scraping of public pages, Tier 2; nothing needs
a login). The Actor runner is apify_social's: start, bounded polls, read the dataset even from a failed
run, and Apify's own per-run dollar cap.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import httpx

from app.config import MARKET, settings
from app.connectors.apify_social import (  # noqa: F401 — ApifyBudgetReached is re-exported for callers
    API_BASE, COST_SETTLE_SECONDS, POLL_WAIT_SECONDS, ApifyBudgetReached, _read, _run_actor, check_monthly_budget,
)
from app.phrases import broader_phrases
from app.query_sets import counter_keywords
from app.raw_archive import archive

IG_ACTOR = "instagram-data-api/instagram-hashtag-stats"
TIKTOK_ACTOR = "parseforge/tiktok-hashtag-analytics-scraper"
TRENDS_ACTOR = "webdata_labs/tiktok-hashtag-trends-scraper"
IG_CHUNK = 50  # 50 x $0.002 stays far under the $0.50 run cap
TIKTOK_CHUNK = 8  # about 30 s a hashtag: 8 stays inside the 10-minute run limit and under the cap
TRENDING_MAX_ROWS = 150
MIN_TAG, MAX_TAG = 3, 40
BROKEN_MIN_TAGS = 5  # a platform that counts none of at least this many hashtags is broken, not short of a few rare tags
_SUFFIX = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def hashtag_for(keyword: str) -> str | None:
    """"dog bed" -> "dogbed": lowercase letters and digits only, the way people write a tag."""
    tag = re.sub(r"[\W_]+", "", keyword.lower())  # letters of any language and digits, the way people write a tag
    return tag if MIN_TAG <= len(tag) <= MAX_TAG else None


def hashtag_candidates(keyword: str) -> list[str]:
    """The tags a phrase may be counted under, most specific first: "foldable aluminum laptop stand" ->
    foldablealuminumlaptopstand, aluminumlaptopstand, laptopstand. A long phrase is rarely a tag anyone uses."""
    tags: list[str] = []
    for phrase in (keyword, *broader_phrases(keyword)):
        tag = hashtag_for(phrase)
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def count_candidates(keyword: str) -> list[str]:
    """The tags worth counting for a phrase: its own and its broadest ("foldable aluminum laptop stand" -> the full tag and
    #laptopstand). The ones in between add cost, not information."""
    candidates = hashtag_candidates(keyword)
    return list(dict.fromkeys([candidates[0], candidates[-1]])) if candidates else []


def tag_for(keyword: str, sizes: dict[str, int] | None = None) -> str | None:
    """The tag a phrase is counted under: of its candidates that have been counted, the one with the most posts (a bigger count
    shows growth sooner: Instagram rounds to 10 posts, so 10 posts are 7% of a 150-post tag and 0.001% of an 887,000-post one);
    the most specific one before any has been counted."""
    candidates = hashtag_candidates(keyword)
    counted = [t for t in candidates if t in (sizes or {})]
    return max(counted, key=lambda t: (sizes[t], -candidates.index(t))) if counted else (candidates[0] if candidates else None)


def all_candidate_hashtags() -> list[str]:
    """Every tag that may be counted for any active keyword, to ask which have been counted and how big they are."""
    return sorted({t for keyword in counter_keywords() for t in count_candidates(keyword)})


def counter_hashtags(sizes: dict[str, int] | None = None) -> list[str]:
    """The clients' own keywords first, then the chart products' phrases, then the fixed query sets, de-duplicated, capped."""
    seen: set[str] = set()
    tags = []
    for keyword in counter_keywords():
        tag = tag_for(keyword, sizes)
        if tag and tag not in seen:
            seen.add(tag)
            tags.append(tag)
    return tags[: settings.social_counters_max_hashtags]


def _count(value) -> int | None:
    """587360 / "587.36 K" / "45.25 m" / "1,234" -> an int; anything else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if value >= 0 else None
    match = re.fullmatch(r"\s*([\d.,]+)\s*([kmb])?\s*", str(value or ""), re.I)
    if not match:
        return None
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    return round(number * _SUFFIX.get((match.group(2) or "").lower(), 1))


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _tag(value) -> str:
    return str(value or "").strip().lower().lstrip("#")


def parse_instagram(item: dict) -> dict | None:
    tag, posts = _tag(item.get("hashtag")), _count(item.get("postsCount"))
    if not tag or not posts:
        return None
    related = [
        {"hashtag": _tag(r.get("hashtag")), "posts": _count(r.get("posts"))}
        for r in (item.get("relatedHashtags") or [])[:10]
        if isinstance(r, dict) and _tag(r.get("hashtag"))
    ]
    return {"platform": "instagram", "hashtag": tag, "posts_total": posts, "views_total": None, "related": related or None}


def parse_tiktok(item: dict) -> dict | None:
    tag, posts = _tag(item.get("hashtagName")), _count(item.get("publishCountAllTime"))
    if not tag or posts is None:
        return None
    return {"platform": "tiktok", "hashtag": tag, "posts_total": posts, "views_total": _count(item.get("videoViewsAllTime")), "related": None}


def parse_trending(item: dict) -> dict | None:
    tag = _tag(item.get("hashtag"))
    if not tag:
        return None
    curve = item.get("popularityCurve")
    return {
        "country": str(item.get("country") or "US"), "period_days": int(item.get("periodDays") or 7),
        "industry_id": str(item.get("industryId") or ""),  # '' = the all-industries list
        "rank": int(item["rank"]) if isinstance(item.get("rank"), (int, float)) else None,
        "hashtag": tag, "hashtag_id": str(item["hashtagId"]) if item.get("hashtagId") is not None else None,
        "posts": _count(item.get("posts")), "views": _count(item.get("views")),
        "momentum": _number(item.get("momentum")), "trend_stage": item.get("trendStage"),
        "volatility": _number(item.get("volatility")), "curve": curve if isinstance(curve, list) else None,
    }


def _chunks(items: list[str], size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


@dataclass
class CounterResult:
    counters: list[dict] = field(default_factory=list)
    trending: list[dict] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    broken: list[str] = field(default_factory=list)  # a whole platform returned nothing usable: the run fails even if another worked
    run_ids: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    monthly_usage_usd: float | None = None


async def _monthly_usage(client: httpx.AsyncClient) -> float | None:
    try:
        return (await _read(client, f"{API_BASE}/users/me/usage/monthly"))["data"].get("totalUsageCreditsUsdAfterVolumeDiscount")
    except Exception:  # noqa: BLE001 — best-effort; the account's own usage limit is the second stop
        return None


async def collect(hashtags: list[str], today: date | None = None, include_trending: bool | None = None) -> CounterResult:
    """One snapshot of every hashtag on both platforms, plus the trending list when enabled. One
    run's failure never affects another's; a hashtag a platform returned nothing for is counted, not lost silently."""
    today = today or datetime.now(timezone.utc).date()
    result = CounterResult()
    headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
    async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
        await check_monthly_budget(client)
        if include_trending is None:
            include_trending = settings.social_counters_trending

        # (label, Actor, input, items expected, hashtags asked for)
        jobs: list[tuple[str, str, dict, int, list[str]]] = []
        for chunk in _chunks(hashtags, IG_CHUNK) if settings.social_counters_instagram else ():
            ig_input = {"hashtags": chunk, "includeTopPosts": False, "includeLatestPosts": False, "maxPostsPerHashtag": 1}
            jobs.append(("instagram", IG_ACTOR, ig_input, len(chunk), chunk))
        for chunk in _chunks(hashtags, TIKTOK_CHUNK) if MARKET.tiktok else ():
            jobs.append(("tiktok", TIKTOK_ACTOR, {"mode": "specificHashtags", "hashtags": chunk, "period": 7, "countryCode": "US", "maxItems": len(chunk)}, len(chunk), chunk))
        if include_trending and MARKET.tiktok:
            jobs.append(("tiktok_trending", TRENDS_ACTOR, {"countries": ["US"], "periods": ["7"], "scanAllIndustries": True, "maxResults": TRENDING_MAX_ROWS}, TRENDING_MAX_ROWS, []))

        semaphore = asyncio.Semaphore(settings.apify_max_concurrent_runs)

        async def run(job):
            async with semaphore:
                return await _run_actor(client, job[1], job[2], job[3])

        outcomes = await asyncio.gather(*(run(job) for job in jobs), return_exceptions=True)

        raw: dict[str, list[dict]] = {}
        returned: dict[str, set[str]] = {"instagram": set(), "tiktok": set()}
        for (label, _, _, _, asked), outcome in zip(jobs, outcomes):
            if isinstance(outcome, BaseException):
                result.failed.append(f"{label}: {outcome}")
                continue
            result.run_ids.append(outcome.run_id)
            if outcome.problem:
                result.failed.append(f"{label}: {outcome.problem}")
            raw.setdefault(label, []).extend(i for i in outcome.items if isinstance(i, dict))
            for item in outcome.items:
                if not isinstance(item, dict):
                    continue
                if label == "tiktok_trending":
                    row = parse_trending(item)
                    if row:
                        result.trending.append({**row, "captured_on": today, "collector_run_id": outcome.run_id})
                else:
                    row = (parse_instagram if label == "instagram" else parse_tiktok)(item)
                    if row:
                        returned[label].add(row["hashtag"])
                        result.counters.append({**row, "captured_on": today, "collector_run_id": outcome.run_id})
        for label in ("instagram", "tiktok"):
            asked, missing = len(set(hashtags)), len(set(hashtags)) - len(returned[label])
            if missing <= 0 or not any(j[0] == label for j in jobs):
                continue
            if missing == asked >= BROKEN_MIN_TAGS:
                # 2026-12-07: the Instagram Actor began answering every hashtag with postsCount "0" and no `posts` text, in both
                # markets. The US run still looked ok on TikTok's rows, so this is its own, louder outcome.
                result.broken.append(f"{label}: none of the {asked} hashtags came back with a post count; the Actor's output may have changed")
            else:
                result.failed.append(f"{label}: {missing} of {asked} hashtags returned no counts")

        for label, items in raw.items():  # the full vendor output, before anything is dropped
            await archive("apify-counters", label, items, run_ids=result.run_ids)

        # A run's cost is only final some seconds after it ends (probed 2026-09-26): re-read it.
        if result.run_ids:
            await asyncio.sleep(COST_SETTLE_SECONDS)
        for run_id in result.run_ids:
            try:
                result.cost_usd += (await _read(client, f"{API_BASE}/actor-runs/{run_id}"))["data"].get("usageTotalUsd") or 0.0
            except Exception:  # noqa: BLE001 — cost reporting is best-effort, the counters are what matter
                break
        result.monthly_usage_usd = await _monthly_usage(client)
    return result
