"""Load what the clients sell into the collectors' search lists.

apps/api publishes the generic search phrases of every client's products into
collector_seed_keywords (migration 0051); each collector run reads them here,
before searching. A read failure (table not migrated yet, a database blip) leaves
the fixed query sets in charge: collection must never stop because of this.
"""

from __future__ import annotations

import logging

from app import query_sets
from app.db import chosen_industries, client_seed_keywords, market_phrases

logger = logging.getLogger(__name__)


async def refresh_market_keywords() -> list[str]:
    """The chart products' phrases, for the hashtag counters only (query_sets.counter_keywords)."""
    try:
        keywords = await market_phrases()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read the chart products' phrases: %s", exc)
        keywords = []
    query_sets.set_market_keywords(keywords)
    return keywords


async def refresh_client_keywords() -> list[str]:
    try:
        keywords = await client_seed_keywords()
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read client search keywords, using the fixed query sets only: %s", exc)
        keywords = []
    query_sets.set_client_keywords(keywords)
    try:
        query_sets.set_chosen_industries(await chosen_industries())
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read the clients' industries, using INGESTION_QUERY_CATEGORIES only: %s", exc)
    return keywords
