"""Reddit source adapter (§12, §33) — real implementation using Reddit's
official OAuth2 API (client_credentials grant — app-only, read-only,
no user login needed, exactly what a "script"-type app registered at
https://www.reddit.com/prefs/apps gives you for free). Feature-flagged
off by default: not because the code is fake, but because Reddit's API
terms changed in 2023 around commercial use and current pricing tiers,
and using this inside a paid product is a real business/legal call the
operator needs to make deliberately — see §11's own note ("must confirm
current commercial terms") before flipping REDDIT_CONNECTOR_ENABLED on.

Setup (all of this is the operator's own action, not something this code
can do for you):
  1. Log into Reddit, go to https://www.reddit.com/prefs/apps, click
     "create another app...", type = "script".
  2. Copy the client ID (under the app name) and secret.
  3. Set REDDIT_CONNECTOR_ENABLED=true, REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET
     in your .env. Consider also setting REDDIT_USER_AGENT to something
     naming your own app — Reddit rate-limits by User-Agent, and a
     generic shared one risks being throttled alongside every other
     deployment using this codebase's default.

Not yet live-tested end to end (no credentials exist in this development
environment) — the OAuth2 flow and endpoint shapes below follow Reddit's
own published API documentation exactly, but treat the first real run as
the actual verification, same as any integration built against docs
rather than a sandbox.
"""

from __future__ import annotations

import asyncio

import httpx

from app.config import settings

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_BASE = "https://oauth.reddit.com"
POSTS_PER_SUBREDDIT = 25
# Reddit's documented OAuth2 rate limit is ~100 queries/min per client —
# generous enough that this delay is about being a considerate citizen
# across a handful of subreddit calls, not about avoiding a hard block
# the way Google Trends' undocumented limit requires.
REQUEST_DELAY_SECONDS = 1.0

# One or two representative subreddits per §14 category (app/llm.py's
# CATEGORY_TAXONOMY) — a starting, deliberately small watchlist to tune
# per pilot client's actual categories, not a claim of coverage. Real,
# well-established subreddits, not placeholders.
SEED_SUBREDDITS: list[str] = [
    "streetwear",
    "sneakers",
    "Fitness",
    "SkincareAddiction",
    "BuyItForLife",
    "CampingGear",
    "gadgets",
]


class RedditConnector:
    def __init__(self) -> None:
        if not settings.reddit_connector_enabled:
            raise RuntimeError(
                "Reddit connector is disabled (reddit_connector_enabled=False). It is gated "
                "on the 2023 API terms/pricing review described in this module's docstring — "
                "a deliberate block, not a bug."
            )
        if not settings.reddit_client_id or not settings.reddit_client_secret:
            raise RuntimeError(
                "reddit_connector_enabled=True but reddit_client_id / reddit_client_secret "
                "are not set — register a 'script' app at https://www.reddit.com/prefs/apps "
                "and set both before this can authenticate."
            )
        self._token: str | None = None

    async def _get_token(self, client: httpx.AsyncClient) -> str:
        if self._token is not None:
            return self._token
        response = await client.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(settings.reddit_client_id, settings.reddit_client_secret),
            headers={"User-Agent": settings.reddit_user_agent},
        )
        response.raise_for_status()
        self._token = response.json()["access_token"]
        return self._token

    async def fetch_signals(self, subreddits: list[str] | None = None) -> tuple[list[tuple[str, str, str, int]], list[str]]:
        """Returns ((source, external_id, raw_text, engagement) tuples,
        subreddits that failed) — same shape as
        GoogleTrendsConnector.fetch_signals(). Pulls each subreddit's
        current "hot" listing (Reddit's own relevance-ranked feed, not a
        raw firehose) — POSTS_PER_SUBREDDIT posts per subreddit.
        """
        subreddits = subreddits or SEED_SUBREDDITS
        items: list[tuple[str, str, str, int]] = []
        failed: list[str] = []

        async with httpx.AsyncClient(timeout=15.0) as client:
            token = await self._get_token(client)
            headers = {"Authorization": f"Bearer {token}", "User-Agent": settings.reddit_user_agent}

            for i, subreddit in enumerate(subreddits):
                if i > 0:
                    await asyncio.sleep(REQUEST_DELAY_SECONDS)
                try:
                    response = await client.get(
                        f"{API_BASE}/r/{subreddit}/hot",
                        params={"limit": POSTS_PER_SUBREDDIT},
                        headers=headers,
                    )
                    response.raise_for_status()
                    items.extend(_parse_listing(subreddit, response.json()))
                except Exception:  # noqa: BLE001 — one subreddit's failure isolated, matches §12's per-source degradation intent
                    failed.append(subreddit)

        return items, failed


def _parse_listing(subreddit: str, payload: dict) -> list[tuple[str, str, str, int]]:
    items: list[tuple[str, str, str, int]] = []
    for child in payload.get("data", {}).get("children", []):
        post = child.get("data", {})
        # Stickied posts are almost always moderator announcements/rules,
        # not organic discussion — real noise for trend detection, so
        # excluded rather than left for the spam filter to (probably)
        # catch by accident.
        if post.get("stickied"):
            continue
        title = (post.get("title") or "").strip()
        if not title:
            continue
        post_id = post.get("id")
        if not post_id:
            continue
        engagement = int(post.get("score") or 0) + int(post.get("num_comments") or 0)
        items.append(("reddit", f"reddit-{post_id}", f"r/{subreddit}: {title}", engagement))
    return items
