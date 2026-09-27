"""Reddit source adapter (§12, §33) — relocated verbatim from
apps/api/app/connectors/reddit.py as part of the ingestion-engine split;
see google_trends.py's module docstring for what "relocated" means here.

Real implementation using Reddit's official OAuth2 API (client_credentials
grant — app-only, read-only, no user login). Feature-flagged off by
default: Reddit's 2023 API terms changed pricing/commercial-use rules,
and using this inside a paid product is a real business/legal call the
operator makes deliberately.

Setup (the operator's own action):
  1. Log into Reddit, go to https://www.reddit.com/prefs/apps, click
     "create another app...", type = "script".
  2. Copy the client ID and secret.
  3. Set REDDIT_CONNECTOR_ENABLED=true, REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET
     here (this service's own .env, not apps/api's — it no longer holds
     these at all post-split).

Not yet live-tested end to end (no credentials exist in this development
environment) — the OAuth2 flow and endpoint shapes follow Reddit's own
published API docs exactly, but the first real run is the actual
verification, same as any integration built against docs rather than a
sandbox.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx

from app.config import settings

TOKEN_URL = "https://www.reddit.com/api/v1/access_token"
API_BASE = "https://oauth.reddit.com"
POSTS_PER_SUBREDDIT = 25
REQUEST_DELAY_SECONDS = 1.0

SOURCE_NAME = "reddit"

# One or two representative subreddits per §14 category — a starting,
# deliberately small watchlist to tune per pilot client's actual
# categories, not a claim of coverage. Real, well-established subreddits.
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
                "Reddit connector is disabled (reddit_connector_enabled=False) — "
                "gated on the 2023 API terms/pricing review, a deliberate block, not a bug."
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

    async def fetch_signals(self, subreddits: list[str] | None = None) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals-shaped dicts, subreddits that
        failed). Pulls each subreddit's current "hot" listing —
        POSTS_PER_SUBREDDIT posts per subreddit."""
        subreddits = subreddits or SEED_SUBREDDITS
        items: list[dict] = []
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
                except Exception:  # noqa: BLE001 — one subreddit's failure isolated
                    failed.append(subreddit)

        return items, failed


def _parse_listing(subreddit: str, payload: dict) -> list[dict]:
    items: list[dict] = []
    for child in payload.get("data", {}).get("children", []):
        post = child.get("data", {})
        if post.get("stickied"):
            continue
        title = (post.get("title") or "").strip()
        if not title:
            continue
        post_id = post.get("id")
        if not post_id:
            continue
        engagement = int(post.get("score") or 0) + int(post.get("num_comments") or 0)
        items.append(
            {
                "source": SOURCE_NAME,
                "external_id": f"reddit-{post_id}",
                "raw_text": f"r/{subreddit}: {title}",
                "engagement": engagement,
                # Evidence (migration 0037).
                "url": f"https://www.reddit.com{post['permalink']}" if post.get("permalink") else None,
                "published_at": datetime.fromtimestamp(post["created_utc"], tz=timezone.utc) if post.get("created_utc") else None,
                "query": subreddit,
                "metrics": {"score": int(post.get("score") or 0), "comments": int(post.get("num_comments") or 0)},
                "collector": "reddit-api",
            }
        )
    return items
