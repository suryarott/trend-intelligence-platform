"""Apify-backed social platform adapters — **Tier 2, vendor-mediated
scraping** for Reddit, Instagram, TikTok, X, Facebook, YouTube, Pinterest,
Threads and Snapchat, via public Apify Store Actors (start a run, poll
until it finishes, then read its dataset — see _run_actor for why not
Apify's one-call `run-sync-get-dataset-items`).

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
session cookies — hold for every Actor below).

Live-verified 2026-09-26 against the user's real (free-plan) account:
7 of 8 seeded platforms returned real data on the first run, and it
caught four real gaps the docs alone didn't surface, all fixed here —
Facebook's run SUCCEEDED but the long-held sync HTTP connection dropped
before returning it (paid-for data lost; hence _run_actor's start/poll/
fetch); Reddit's upVotes/numberOfComments only exist with
`includeMediaLinks` on, and without `skip*` flags 6 of 10 paid items
were community/comment records, not posts; Pinterest's `maxItems` is
per keyword (58 items against a cap of 10); and Pinterest search mode
returns `repin_count: null`, now stored as NULL engagement rather than a
misleading 0.

Facebook and Snapchat were removed 2026-10-03: neither can do keyword/
trend discovery logged-out (public page URLs / usernames only), so they
produced brand monitoring at best. Recoverable from git history.

Replaces apify_reddit.py (2026-09-26, same day) — Reddit folded in as
one platform among many; its SOURCE_NAME (`apify_reddit`) is unchanged.
"""

from __future__ import annotations

import asyncio
import dataclasses
import math
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

import httpx

from app.config import MARKET, settings
from app.db import enabled_in_admin
from app.query_sets import QUERY_SET_VERSION, active_subreddits, client_keywords, social_hashtags, social_keywords
from app.quota import try_reserve

API_BASE = "https://api.apify.com/v2"


class ApifyBudgetReached(RuntimeError):
    """The Apify account has used its month's budget; nothing more is started."""


async def check_monthly_budget(client: "httpx.AsyncClient") -> float | None:
    """Raises ApifyBudgetReached when the account's spend this billing month is at settings.apify_monthly_budget_usd.
    Returns the spend, or None when Apify could not be asked (the account's own usage limit is the second stop)."""
    try:
        used = (await _read(client, f"{API_BASE}/users/me/usage/monthly"))["data"].get("totalUsageCreditsUsdAfterVolumeDiscount")
    except Exception:  # noqa: BLE001 — best-effort
        return None
    if used is not None and used >= settings.apify_monthly_budget_usd:
        raise ApifyBudgetReached(f"Apify budget reached: ${used:.2f} used this month of ${settings.apify_monthly_budget_usd:.2f}")
    return used


# One shared daily budget across every platform, so enabling more
# platforms can't silently multiply spend past what the operator set.
BUDGET_KEY = "apify"
# Passed to Apify as the run's own timeout, so an Actor that hangs stops
# on Apify's side (and stops billing) rather than only on ours. 600, not
# 300: live, Reddit with includeMediaLinks (it opens each post for vote
# counts) timed out at 300s on 13 of 14 pages. These Actors bill per
# result, so a longer ceiling doesn't raise the per-item price.
ACTOR_RUN_TIMEOUT_SECONDS = 600
POLL_WAIT_SECONDS = 60  # Apify's own maximum for waitForFinish
# Backstop past the Actor's own timeout — if a run still isn't terminal
# by then, it's aborted so it can't keep billing unwatched.
POLL_DEADLINE_SECONDS = ACTOR_RUN_TIMEOUT_SECONDS + 120
MAX_READ_ATTEMPTS = 3
_TERMINAL = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}
# Live-observed: a run's usageTotalUsd is understated at the moment it
# goes terminal (Facebook read $0.001 at completion, $0.031 minutes
# later) — charges settle afterwards. Costs are re-read after this wait.
COST_SETTLE_SECONDS = 30
# The doc's rules 2 and 5 (factual extraction, transform don't
# reproduce): post bodies are creative text, so only a short snippet is
# stored — same ~200-char scale as scraping/run.py's _article_to_signal.
SNIPPET_CHARS = 200


def _snippet(text: str | None) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= SNIPPET_CHARS else text[: SNIPPET_CHARS - 1].rstrip() + "…"


def _engagement(*values) -> int | None:
    """None, not 0, when the platform gave no counts at all — raw_signals'
    own convention ("Null where a source has no such number"). Negative
    values are sentinels some Actors use for hidden counts, not real."""
    counts = [int(v) for v in values if v is not None and int(v) >= 0]
    return sum(counts) if counts else None


def _per_seed(cap: int, seeds: list[str]) -> int:
    """Callers pass seeds already trimmed by _fit_seeds, so len(seeds) <=
    cap and per-seed x seeds never exceeds the cap."""
    return max(1, cap // max(len(seeds), 1))


def _fit_seeds(seeds: list[str], limit: int, today: date | None = None, pinned: int = 0) -> list[str]:
    """At most `limit` seeds. Before this, a cap smaller than the seed
    count still requested 1 item per seed (cap 3 with 6 keywords asked for
    6 items). When seeds have to be dropped, a different window is taken
    each day (rotating by date) so every seed is still covered over a few
    days instead of the same tail always being skipped."""
    if limit <= 0 or len(seeds) <= limit:
        return seeds
    # The first `pinned` seeds (the clients' own products) are always searched;
    # only the rest take turns.
    pinned = min(pinned, limit)
    rest = seeds[pinned:]
    room = limit - pinned
    if not rest or room <= 0:
        return seeds[:pinned]
    offset = ((today or date.today()).toordinal() * room) % len(rest)
    return seeds[:pinned] + [rest[(offset + i) % len(rest)] for i in range(min(room, len(rest)))]


def _csv(value: str) -> list[str]:
    return [part.strip() for part in value.split(",") if part.strip()]


def _ts(value) -> datetime | None:
    """A platform timestamp -> aware UTC datetime. Formats seen live: ISO
    8601 with Z or an offset, epoch seconds (int or numeric string), and
    X's "Sun Mar 31 16:15:28 +0000 2024". Unparseable -> None, never a guess."""
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
            return datetime.fromtimestamp(int(value), tz=timezone.utc)
        text = str(value)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            parsed = parsedate_to_datetime(text)
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _metrics(**counts) -> dict[str, int] | None:
    """Named counts, kept separate (migration 0037) instead of only being
    summed into one engagement number. Same None/negative rules as
    _engagement."""
    kept = {k: int(v) for k, v in counts.items() if v is not None and int(v) >= 0}
    return kept or None


def _last_path_part(url: str | None) -> str | None:
    parts = [p for p in (url or "").split("?")[0].split("/") if p]
    return parts[-1] if parts else None


@dataclass
class Item:
    id: str
    text: str
    engagement: int | None
    url: str | None = None
    published_at: datetime | None = None
    query: str | None = None  # the seed that found it, when the Actor says
    metrics: dict | None = None


# An Item, or None to drop the item.
Parsed = Item | None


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
    # Cap on queries per pull, for Actors that bill per query as well as
    # per item (X). None = as many as the item cap allows.
    max_queries: int | None = None
    # False for a platform that is searched by something other than the clients' products (Reddit: fixed subreddits).
    client_linked: bool = True


def _parse_reddit(item: dict) -> Parsed:
    if item.get("dataType") != "post" or not item.get("id") or not item.get("title"):
        return None
    community = item.get("communityName") or "r/unknown"  # already "r/<name>"-shaped
    return Item(
        item["id"], f"{community}: {_snippet(item['title'])}",
        _engagement(item.get("upVotes"), item.get("numberOfComments")),
        url=item.get("url"), published_at=_ts(item.get("createdAt")),
        query=community.removeprefix("r/") if item.get("communityName") else None,
        metrics=_metrics(upvotes=item.get("upVotes"), comments=item.get("numberOfComments")),
    )


def _parse_instagram(item: dict) -> Parsed:
    if not item.get("id") or not item.get("caption"):
        return None
    return Item(
        item["id"], f"Instagram post: {_snippet(item['caption'])}",
        _engagement(item.get("likesCount"), item.get("commentsCount")),
        url=item.get("url"), published_at=_ts(item.get("timestamp")),
        query=_last_path_part(item.get("inputUrl")),  # .../explore/tags/<hashtag>
        metrics=_metrics(likes=item.get("likesCount"), comments=item.get("commentsCount")),
    )


def _parse_tiktok(item: dict) -> Parsed:
    if not item.get("id") or not item.get("text"):
        return None
    # Interactions only — playCount is views, orders of magnitude larger,
    # and would drown every other platform's engagement numbers. Views are
    # still kept, separately, in metrics.
    engagement = _engagement(item.get("diggCount"), item.get("commentCount"), item.get("shareCount"))
    return Item(
        item["id"], f"TikTok: {_snippet(item['text'])}", engagement,
        url=item.get("webVideoUrl"), published_at=_ts(item.get("createTimeISO") or item.get("createTime")),
        query=item.get("searchQuery"),
        metrics=_metrics(likes=item.get("diggCount"), comments=item.get("commentCount"), shares=item.get("shareCount"),
                         views=item.get("playCount"), saves=item.get("collectCount"),
                         followers=(item.get("authorMeta") or {}).get("fans")),  # the author's audience, to see reach beyond it
    )


def _parse_x(item: dict) -> Parsed:
    if not item.get("id") or not item.get("text"):
        return None
    engagement = _engagement(item.get("likeCount"), item.get("retweetCount"), item.get("replyCount"))
    return Item(
        item["id"], f"X post: {_snippet(item['text'])}", engagement,
        url=item.get("url"), published_at=_ts(item.get("createdAt")),
        metrics=_metrics(likes=item.get("likeCount"), reposts=item.get("retweetCount"), replies=item.get("replyCount"),
                         quotes=item.get("quoteCount"), views=item.get("viewCount"), bookmarks=item.get("bookmarkCount")),
    )


def _parse_youtube(item: dict) -> Parsed:
    if not item.get("id") or not item.get("title"):
        return None
    channel = item.get("channelName") or "unknown channel"
    return Item(
        item["id"], f"YouTube ({channel}): {_snippet(item['title'])}",
        _engagement(item.get("likes"), item.get("commentsCount")),
        url=item.get("url"), published_at=_ts(item.get("date")), query=item.get("input"),
        metrics=_metrics(views=item.get("viewCount"), likes=item.get("likes"), comments=item.get("commentsCount"),
                         followers=item.get("numberOfSubscribers")),  # the channel's audience, to see reach beyond it
    )


def _parse_pinterest(item: dict) -> Parsed:
    text = item.get("title") or item.get("description")
    if not item.get("id") or not text:
        return None
    return Item(
        item["id"], f"Pinterest pin: {_snippet(text)}", _engagement(item.get("repin_count")),
        url=item.get("pin_url"), published_at=_ts(item.get("created_at")),
        metrics=_metrics(repins=item.get("repin_count")),
    )


def _parse_threads(item: dict) -> Parsed:
    if not item.get("post_id") or not item.get("text"):
        return None
    engagement = _engagement(item.get("like_count"), item.get("reply_count"), item.get("repost_count"))
    return Item(
        item["post_id"], f"Threads post: {_snippet(item['text'])}", engagement,
        url=item.get("url"), published_at=_ts(item.get("posted_at")),
        metrics=_metrics(likes=item.get("like_count"), replies=item.get("reply_count"),
                         reposts=item.get("repost_count"), quotes=item.get("quote_count")),
    )


def _tiktok_runs(seeds: list[str], cap: int) -> list[dict]:
    run = {"searchQueries": seeds, "resultsPerPage": _per_seed(cap, seeds)}
    if settings.apify_tiktok_date_filter or settings.apify_tiktok_sorting:
        run["searchSection"] = "/video"  # the Actor refuses its video filters without it
        if settings.apify_tiktok_date_filter:
            run["videoSearchDateFilter"] = settings.apify_tiktok_date_filter
        if settings.apify_tiktok_sorting:
            run["videoSearchSorting"] = settings.apify_tiktok_sorting
    return [run]


def _youtube_runs(seeds: list[str], cap: int) -> list[dict]:
    run = {"searchQueries": seeds, "maxResults": _per_seed(cap, seeds), "maxResultsShorts": 0, "maxResultStreams": 0}
    if settings.apify_youtube_date_filter:
        run["dateFilter"] = settings.apify_youtube_date_filter
    if settings.apify_youtube_sorting:
        run["sortingOrder"] = settings.apify_youtube_sorting
    return [run]


PLATFORMS: dict[str, Platform] = {
    p.key: p
    for p in (
        Platform(
            key="reddit",
            source="apify_reddit",
            actor_id="trudax/reddit-scraper-lite",
            seeds=active_subreddits,
            client_linked=False,
            # Field names from the Actor's own input schema (read live).
            # `sort` only applies to its search mode, so "hot" goes in the
            # URL instead. includeMediaLinks is what adds upVotes/
            # numberOfComments; the skip* flags stop paid items being
            # spent on community/comment/user records; NSFW off since
            # this feeds client-facing trends.
            build_runs=lambda seeds, cap: [
                {
                    "startUrls": [{"url": f"https://www.reddit.com/r/{name}/hot/"} for name in seeds],
                    "maxItems": cap,
                    "maxPostCount": _per_seed(cap, seeds),
                    "skipComments": True,
                    "skipCommunity": True,
                    "skipUserPosts": True,
                    "includeMediaLinks": True,
                    "includeNSFW": False,
                    "proxy": {"useApifyProxy": True},
                }
            ],
            parse=_parse_reddit,
        ),
        Platform(
            key="instagram",
            source="apify_instagram",
            actor_id="apify/instagram-hashtag-scraper",
            seeds=social_hashtags,
            build_runs=lambda seeds, cap: [{"hashtags": seeds, "resultsType": "posts", "resultsLimit": _per_seed(cap, seeds)}],
            parse=_parse_instagram,
        ),
        Platform(
            key="tiktok",
            source="apify_tiktok",
            actor_id="clockworks/tiktok-scraper",
            seeds=social_keywords,
            build_runs=_tiktok_runs,
            parse=_parse_tiktok,
        ),
        Platform(
            key="x",
            source="apify_x",
            actor_id="apidojo/tweet-scraper",
            seeds=social_keywords,
            build_runs=lambda seeds, cap: [{"searchTerms": seeds, "maxItems": cap, "sort": "Top", "tweetLanguage": "en"}],
            parse=_parse_x,
            min_items=50,
            max_queries=5,
        ),
        Platform(
            key="youtube",
            source="apify_youtube",
            actor_id="streamers/youtube-scraper",
            seeds=social_keywords,
            build_runs=_youtube_runs,
            parse=_parse_youtube,
        ),
        Platform(
            key="pinterest",
            source="apify_pinterest",
            actor_id="bovi/pinterest-scraper",
            seeds=social_keywords,
            # maxItems is per keyword, not total (live run: 58 items
            # against a cap of 10) — split the cap like every other Actor.
            build_runs=lambda seeds, cap: [{"keywords": seeds, "maxItems": _per_seed(cap, seeds)}],
            parse=_parse_pinterest,
        ),
        Platform(
            key="threads",
            source="apify_threads",
            actor_id="themineworks/threads-scraper",
            seeds=social_keywords,
            build_runs=lambda seeds, cap: [
                {"mode": "search", "searchQuery": query, "maxPosts": _per_seed(cap, seeds), "resultType": "top"}
                for query in seeds
            ],
            parse=_parse_threads,
        ),
    )
}


class ApifyRunError(Exception):
    pass


def _checked(response: httpx.Response):
    if response.status_code >= 400:
        # Apify returns a structured {error: {type, message}} body on 4xx —
        # read it rather than surfacing only a bare status code.
        try:
            detail = (response.json().get("error") or {}).get("message") or response.text
        except ValueError:
            detail = response.text
        raise ApifyRunError(f"Apify {response.status_code}: {detail}")
    return response.json()


async def _read(client: httpx.AsyncClient, url: str, params: dict | None = None):
    """GETs are safe to retry (reading a run's status or its dataset
    never starts or re-bills anything) — the POST that starts a run is
    deliberately never retried, since a retry could start a second one."""
    for attempt in range(MAX_READ_ATTEMPTS):
        try:
            return _checked(await client.get(url, params=params))
        except httpx.TransportError:
            if attempt == MAX_READ_ATTEMPTS - 1:
                raise
            await asyncio.sleep(2**attempt)


@dataclass
class RunOutcome:
    run_id: str
    items: list[dict]
    cost_usd: float | None  # as of completion — provisional, see COST_SETTLE_SECONDS
    problem: str | None  # None only for a clean SUCCEEDED run


async def _run_actor(
    client: httpx.AsyncClient, actor_id: str, run_input: dict, max_items: int, timeout_seconds: int = ACTOR_RUN_TIMEOUT_SECONDS,
    max_charge_usd: float | None = None,  # some Actors refuse a ceiling below their own minimum (Pinterest search: $1)
) -> RunOutcome:
    """Start the run, poll until it's terminal, then read its dataset.

    Not Apify's one-call `run-sync-get-dataset-items`: live-tested
    2026-09-26, Facebook's run SUCCEEDED on Apify's side while that single
    long-held HTTP connection was dropped before returning, so data that
    had already been paid for was lost. Here the run's ID is known within
    one short request, every later wait is a bounded, retryable poll, and
    the finished run reports its real cost (usageTotalUsd) — which the
    sync endpoint never exposed.

    Two hard caps are enforced by Apify itself, not just by our inputs (an
    Actor can misread its own input fields, as Pinterest did): `maxItems`
    caps how many results a pay-per-result Actor may bill, and
    `maxTotalChargeUsd` caps the run's total dollar charge under any
    pricing model.
    """
    # `owner~name`, not the Store's `owner/name` — a slash splits the path.
    actor_path = actor_id.replace("/", "~")
    started = _checked(
        await client.post(
            f"{API_BASE}/acts/{actor_path}/runs",
            params={
                "timeout": timeout_seconds,
                "waitForFinish": 0,
                "maxItems": max_items,
                "maxTotalChargeUsd": max_charge_usd if max_charge_usd is not None else settings.apify_max_charge_usd_per_run,
            },
            json=run_input,
        )
    )
    run = started["data"]
    deadline = time.monotonic() + timeout_seconds + (POLL_DEADLINE_SECONDS - ACTOR_RUN_TIMEOUT_SECONDS)
    while run.get("status") not in _TERMINAL:
        if time.monotonic() > deadline:
            # Backstop only — the Actor's own timeout should have ended it.
            await client.post(f"{API_BASE}/actor-runs/{run['id']}/abort")
            run = (await _read(client, f"{API_BASE}/actor-runs/{run['id']}"))["data"]
            break
        run = (await _read(client, f"{API_BASE}/actor-runs/{run['id']}", {"waitForFinish": POLL_WAIT_SECONDS}))["data"]

    # Read even a failed/timed-out run's dataset: whatever it did save was
    # already billed, so discarding it would only waste the spend.
    items = await _read(client, f"{API_BASE}/datasets/{run['defaultDatasetId']}/items", {"clean": "true"})
    if not isinstance(items, list):
        raise ApifyRunError(f"Apify dataset returned {type(items).__name__}, expected a list")
    problem = None if run.get("status") == "SUCCEEDED" else f"run {run.get('status')}: {run.get('statusMessage')}"
    return RunOutcome(run_id=run["id"], items=items, cost_usd=run.get("usageTotalUsd"), problem=problem)


@dataclass
class PlatformResult:
    signals: list[dict]
    failed: list[str]
    cost_usd: float = 0.0
    run_ids: list[str] = field(default_factory=list)
    stale_dropped: int = 0  # older than apify_max_item_age_days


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
        if settings.apify_client_keywords_only:
            self.platforms = [p for p in self.platforms if p.client_linked]
        if not MARKET.tiktok:
            self.platforms = [p for p in self.platforms if p.key != "tiktok"]
        self.monthly_usage_usd: float | None = None

    async def drop_disabled_platforms(self) -> list[str]:
        """Producer-side kill switch: remove platforms whose source is
        disabled in Admin -> Sources, so they are neither run nor billed.
        Returns the dropped sources."""
        allowed = await enabled_in_admin(p.source for p in self.platforms)
        dropped = [p.source for p in self.platforms if p.source not in allowed]
        self.platforms = [p for p in self.platforms if p.source in allowed]
        return dropped

    async def fetch_all(self) -> dict[str, PlatformResult]:
        """{source: PlatformResult} — one platform's failure never
        affects another's, same isolation as every other connector here."""
        # Apify's free plan allows 5 concurrent Actor runs; exceeding the
        # account's limit fails runs rather than queueing them.
        semaphore = asyncio.Semaphore(settings.apify_max_concurrent_runs)
        headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
        # Every request is short now (a poll waits at most 60s server-side).
        async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
            await check_monthly_budget(client)  # before anything is started, not after it is billed
            gathered = await asyncio.gather(
                *(self._fetch_platform(client, semaphore, p) for p in self.platforms), return_exceptions=True
            )
            # return_exceptions: an unexpected error in one platform (a bug,
            # a Redis outage in try_reserve) must not discard the results
            # other platforms already paid for.
            results = [
                r if isinstance(r, PlatformResult) else PlatformResult([], [f"{type(r).__name__}: {r}"])
                for r in gathered
            ]
            if any(r.run_ids for r in results):
                await asyncio.sleep(COST_SETTLE_SECONDS)
                for result in results:
                    await self._settle_cost(client, result)
            self.monthly_usage_usd = await self._monthly_usage(client)
        return {platform.source: result for platform, result in zip(self.platforms, results)}

    async def fetch_creator_roster(self, seeds: list[str]) -> dict[str, PlatformResult]:
        """Fetch a capped batch from the public creator roster on TikTok/YouTube.

        One actor run per enabled platform keeps the roster pull inside the
        existing per-run charge ceiling. Each platform uses the shared daily
        item quota and Admin -> Sources switch like other Apify jobs.
        """
        wanted = [p for p in self.platforms if p.key in {"tiktok", "youtube"}]
        results: dict[str, PlatformResult] = {}
        if not wanted:
            return results
        semaphore = asyncio.Semaphore(max(1, settings.apify_max_concurrent_runs))
        headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
        async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
            await check_monthly_budget(client)

            async def fetch(platform: Platform) -> PlatformResult:
                # _fetch_platform applies the daily quota, rotates this full
                # seed list down to the actor item cap, and enforces the
                # Apify-side maxTotalChargeUsd for the run.
                return await self._fetch_platform(
                    client, semaphore, dataclasses.replace(platform, seeds=lambda: seeds),
                    cap=settings.apify_max_items_per_platform,
                )

            gathered = await asyncio.gather(*(fetch(p) for p in wanted), return_exceptions=True)
            for platform, result in zip(wanted, gathered):
                if isinstance(result, Exception):
                    results[platform.source] = PlatformResult([], [f"{type(result).__name__}: {result}"])
                else:
                    for signal in result.signals:
                        signal["query_set_version"] = "creator-roster-2026-10-10.1"
                    results[platform.source] = result
            if any(result.run_ids for result in results.values()):
                await asyncio.sleep(COST_SETTLE_SECONDS)
                for result in results.values():
                    await self._settle_cost(client, result)
            self.monthly_usage_usd = await self._monthly_usage(client)
        return results

    async def _settle_cost(self, client: httpx.AsyncClient, result: PlatformResult) -> None:
        """Replace the at-completion cost with the settled one. Keeps the
        provisional figure if a re-read fails — never blocks the data."""
        settled = 0.0
        for run_id in result.run_ids:
            try:
                settled += (await _read(client, f"{API_BASE}/actor-runs/{run_id}"))["data"].get("usageTotalUsd") or 0.0
            except Exception:  # noqa: BLE001 — cost reporting is best-effort, the signals are what matter
                return
        result.cost_usd = settled

    async def _monthly_usage(self, client: httpx.AsyncClient) -> float | None:
        """The account's authoritative spend this billing cycle — doesn't
        depend on per-run settlement timing at all."""
        try:
            usage = (await _read(client, f"{API_BASE}/users/me/usage/monthly"))["data"]
            return usage.get("totalUsageCreditsUsdAfterVolumeDiscount")
        except Exception:  # noqa: BLE001 — best-effort
            return None

    async def fetch_for_keywords(
        self, keywords: list[str], platform_keys: list[str], items_per_keyword: int, max_cost_usd: float,
    ) -> dict[str, PlatformResult]:
        """An on-demand pull for just these keywords (a client's new products), one Actor run per keyword and platform
        (several keywords in one TikTok run under-deliver), `apify_max_concurrent_runs` at a time as soon as a slot frees (a
        TikTok run takes 20 s to 3 minutes, and groups that each waited for their slowest took 15 minutes for 15 phrases).
        A run is not started once max_cost_usd has been spent; those already running finish. {source: result}."""
        wanted = [p for p in self.platforms if p.key in platform_keys]
        gate = asyncio.Semaphore(max(1, settings.apify_max_concurrent_runs))
        inner = asyncio.Semaphore(max(1, len(keywords) * len(wanted)))  # _fetch_platform's own limit: the gate above is the real one
        headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
        results = {p.source: PlatformResult([], []) for p in wanted}
        spent = 0.0
        stopped = False

        async def one(client: httpx.AsyncClient, keyword: str, platform: Platform) -> PlatformResult | None:
            nonlocal spent, stopped
            async with gate:
                if spent >= max_cost_usd:  # checked when the run is about to start, not when it was queued
                    stopped = True
                    return None
                single = dataclasses.replace(platform, seeds=lambda: [keyword])
                outcome = await self._fetch_platform(client, inner, single, cap=max(items_per_keyword, platform.min_items))
                spent += outcome.cost_usd
                return outcome

        async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
            await check_monthly_budget(client)
            jobs = [(keyword, p) for keyword in keywords for p in wanted]
            gathered = await asyncio.gather(*(one(client, keyword, p) for keyword, p in jobs), return_exceptions=True)
            for (keyword, platform), outcome in zip(jobs, gathered):
                result = results[platform.source]
                if outcome is None:
                    continue
                if not isinstance(outcome, PlatformResult):
                    result.failed.append(f"{type(outcome).__name__}: {outcome}")
                    continue
                result.signals.extend(outcome.signals)
                result.failed.extend(outcome.failed)
                result.run_ids.extend(outcome.run_ids)
                result.stale_dropped += outcome.stale_dropped
                result.cost_usd += outcome.cost_usd
            if stopped:
                for result in results.values():
                    result.failed.append(f"stopped at ${spent:.2f}: the budget for this pull is ${max_cost_usd:.2f}")
            if any(r.run_ids for r in results.values()):
                await asyncio.sleep(COST_SETTLE_SECONDS)
                for result in results.values():
                    await self._settle_cost(client, result)
            self.monthly_usage_usd = await self._monthly_usage(client)
        return results

    async def _fetch_platform(
        self, client: httpx.AsyncClient, semaphore: asyncio.Semaphore, platform: Platform, cap: int | None = None,
    ) -> PlatformResult:
        seeds = platform.seeds()
        if not seeds:
            return PlatformResult([], ["no seeds configured"])

        cap = cap or max(settings.apify_max_items_per_platform, platform.min_items)
        own = {k.lower() for k in client_keywords()}
        pinned = 0
        while pinned < len(seeds) and seeds[pinned].lower() in own:  # the clients' keywords lead the list
            pinned += 1
        seeds = _fit_seeds(seeds, min(cap, platform.max_queries or cap), pinned=pinned)
        # Reserved before any call, sized to the worst case (every
        # requested item billed) — the real cost is only known after the
        # run finishes, too late to stop it. Costs differ across platforms
        # on the shared key; quota.py's TTL check (count == cost) still
        # only fires on a fresh key.
        if not await try_reserve(BUDGET_KEY, settings.apify_daily_item_budget, period="day", cost=cap):
            return PlatformResult([], ["daily Apify item budget exhausted"])

        result = PlatformResult([], [])
        runs = platform.build_runs(seeds, cap)
        max_items_per_run = max(1, math.ceil(cap / max(len(runs), 1)))
        for run_input in runs:
            try:
                # Held for the whole run: Apify's concurrency limit counts
                # running Actor runs, not open HTTP requests.
                async with semaphore:
                    outcome = await _run_actor(client, platform.actor_id, run_input, max_items_per_run)
            except Exception as exc:  # noqa: BLE001 — one run's failure isolated from the platform's other runs
                result.failed.append(str(exc) or type(exc).__name__)
                continue
            result.run_ids.append(outcome.run_id)
            result.cost_usd += outcome.cost_usd or 0.0
            if outcome.problem:
                result.failed.append(outcome.problem)
            result.signals.extend(self._parse_items(platform, outcome, run_input, result))
        return result

    @staticmethod
    def _parse_items(platform: Platform, outcome: RunOutcome, run_input: dict, result: PlatformResult) -> list[dict]:
        """Per-item isolation: one malformed item (a non-dict, a
        non-numeric count) is skipped and reported instead of raising out
        of the platform, which used to throw away the whole platform's
        already-paid-for results (and, via gather, every other platform's)."""
        max_age = settings.apify_max_item_age_days
        cutoff = datetime.now(timezone.utc) - timedelta(days=max_age) if max_age > 0 else None
        # A single-query run (Threads) knows its query even when the Actor
        # doesn't echo it back per item.
        run_query = run_input.get("searchQuery")
        signals, bad, first_error = [], 0, None
        for raw in outcome.items:
            try:
                if not isinstance(raw, dict) or (item := platform.parse(raw)) is None:
                    continue
            except Exception as exc:  # noqa: BLE001
                bad += 1
                first_error = first_error or f"{type(exc).__name__}: {exc}"
                continue
            if cutoff is not None and item.published_at is not None and item.published_at < cutoff:
                result.stale_dropped += 1
                continue
            signals.append(
                {
                    "source": platform.source,
                    "external_id": f"{platform.source}-{item.id}",
                    "raw_text": item.text,
                    "engagement": item.engagement,
                    "url": item.url,
                    "published_at": item.published_at,
                    "query": item.query or run_query,
                    "metrics": item.metrics,
                    "collector": platform.actor_id,
                    "collector_run_id": outcome.run_id,
                    "query_set_version": QUERY_SET_VERSION,
                }
            )
        if bad:
            result.failed.append(f"{bad} item(s) failed to parse, first: {first_error}")
        return signals
