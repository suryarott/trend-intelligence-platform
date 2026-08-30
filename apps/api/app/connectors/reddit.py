"""Reddit source adapter (§12) — feature-flagged off, licensing not cleared.

The sprint plan gates this explicitly: "Reddit only if licensing gate
cleared." That check hasn't happened as of Sprint 3-4 — the curated seed
list (app/ingestion/seed_list.py) is the one live source this sprint.

Same "no fake success" pattern as Shopify (app/connectors/shopify.py) and
Google Trends (app/connectors/google_trends.py): disabled by default,
fails loudly if someone flips the flag on without real API credentials.
"""

from __future__ import annotations

from app.config import settings


class RedditConnector:
    """Not wired to any task yet — see module docstring."""

    def __init__(self) -> None:
        if not settings.reddit_connector_enabled:
            raise RuntimeError(
                "Reddit connector is disabled (reddit_connector_enabled=False). It is gated "
                "on a licensing check the sprint plan calls out explicitly, which hasn't "
                "cleared yet — see app/connectors/reddit.py module docstring. This is a "
                "deliberate block, not a bug."
            )
        if not settings.reddit_client_id or not settings.reddit_client_secret:
            raise RuntimeError(
                "reddit_connector_enabled=True but reddit_client_id / reddit_client_secret "
                "are not set — cannot construct RedditConnector."
            )

    async def fetch_signals(self, subreddits: list[str]) -> list[dict]:
        raise NotImplementedError(
            "Reddit API integration not yet implemented — blocked on the licensing gate "
            "described in this module's docstring."
        )
