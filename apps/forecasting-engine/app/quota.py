"""Copied from apps/ingestion-engine/app/quota.py (same mechanism, byte-
for-byte), ahead of Sprint 12's DataForSEO keyword-intelligence pipeline
(docs/FORECASTING_ENGINE_PLAN.md §4) — that job needs exactly this
"atomically claim N against a calendar-bucketed budget, before the real
API call" guard, reusing the pattern rather than inventing a second one,
per the plan doc's own instruction ("Reuse the existing Redis daily-budget
guard... rather than building a second one in the new service").

Not imported from apps/ingestion-engine directly: that would couple two
otherwise-independent services' deployments to each other for one small,
dependency-free module — the same no-coupling reasoning app/db.py's own
docstring gives for hand-copying table shapes instead of importing
apps/api's ORM.

Backed by this service's own Redis (database index 2, already isolated
from apps/api's and apps/ingestion-engine's — see app/config.py) rather
than in-process state, so the count survives a worker restart mid-period.
"""

from __future__ import annotations

from datetime import datetime, timezone

import redis.asyncio as redis

from app.config import settings

_TTL_SECONDS = {"month": 35 * 24 * 3600, "day": 2 * 24 * 3600}  # comfortably past the bucket's own length


def _key(source: str, period: str) -> str:
    # Calendar bucket (UTC) — a new key (a fresh budget) starts
    # automatically at the period boundary, no reset job needed.
    now = datetime.now(timezone.utc)
    bucket = now.strftime("%Y-%m-%d") if period == "day" else now.strftime("%Y-%m")
    return f"quota:{source}:{bucket}"


async def try_reserve(source: str, limit: int, period: str = "month", cost: int = 1) -> bool:
    """Atomically claims `cost` against `source`'s budget for this period
    ("day" or "month") and returns whether that claim fits under `limit`.
    Call this *before* the actual API request, not after — see
    apps/ingestion-engine/app/quota.py's identical docstring for the full
    reasoning (first-reservation TTL setup, always-increments-past-limit
    behavior, constant-cost-per-source assumption).

    A fresh client per call, not a cached module-level one — found live
    (2026-09-20, running product_keyword_refresh then category_popularity
    back-to-back in the same worker process): a cached client binds to
    whichever asyncio event loop first touched it, and every Celery task
    here runs inside its own asyncio.run() (app/jobs/*.py), so a second
    task in the same long-lived worker process raised "Future attached to
    a different loop" — the exact bug app/db.py::session() already exists
    to avoid for this service's Postgres engine, just never applied here.
    A quota check is once per job run, not a hot path, so paying for a
    fresh connection each time costs nothing worth optimizing for."""
    client = redis.from_url(settings.redis_url)
    try:
        key = _key(source, period)
        count = await client.incrby(key, cost)
        if count == cost:
            await client.expire(key, _TTL_SECONDS[period])
        return count <= limit
    finally:
        await client.aclose()
