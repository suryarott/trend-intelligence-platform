"""Google Trends source adapter (§12) — feature-flagged off, not licensed.

[NEEDS VALIDATION] Google Trends has no official public API. The common
approach — pytrends — scrapes Google's own web UI, which carries real
ToS risk at any real traffic volume. A decision between pytrends and a
licensed provider (e.g. SerpApi's Trends endpoint) hasn't been made as of
Sprint 3-4; the curated seed list (app/ingestion/seed_list.py) is the one
live source this sprint.

Same "no fake success" pattern as Shopify (app/connectors/shopify.py) and
Reddit (app/connectors/reddit.py): disabled by default, fails loudly if
someone flips the flag on without actually wiring a real client in below.
"""

from __future__ import annotations

from app.config import settings


class GoogleTrendsConnector:
    """Not wired to any task yet — see module docstring."""

    def __init__(self) -> None:
        if not settings.google_trends_connector_enabled:
            raise RuntimeError(
                "Google Trends connector is disabled (google_trends_connector_enabled=False). "
                "It is gated on a pytrends-vs-licensed-provider decision that hasn't been made "
                "yet — see app/connectors/google_trends.py module docstring. This is a "
                "deliberate block, not a bug."
            )

    async def fetch_signals(self) -> list[dict]:
        raise NotImplementedError(
            "No Google Trends client implemented yet — blocked on the provider decision "
            "described in this module's docstring."
        )
