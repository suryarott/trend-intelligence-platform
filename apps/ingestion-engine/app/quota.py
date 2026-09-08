"""Free-tier request budget guard for hosted-API connectors (amazon.py,
tiktok.py, youtube.py) whose free plans cap total requests at a number
small enough (200/month, 100/month, 10,000 units/day respectively — see
each connector's own docstring) that a bug or an over-eager beat schedule
could burn the whole budget in one run. Same "bounded, explicit budget"
reasoning the architecture doc's NFR1 Cost Governor applies to LLM spend,
applied here to a different metered resource.

Backed by this service's own Redis (the Celery broker's database index,
already isolated from apps/api's — see config.py) rather than in-process
state, so the count survives a worker restart mid-period — unlike
router.py's decision cache, which genuinely doesn't need to (a stale
routing guess just costs one extra probe; losing count against a hard
cap costs real, unrecoverable quota).
"""

from __future__ import annotations

from datetime import datetime, timezone

import redis.asyncio as redis

from app.config import settings

_client: redis.Redis | None = None

_TTL_SECONDS = {"month": 35 * 24 * 3600, "day": 2 * 24 * 3600}  # comfortably past the bucket's own length


def _get_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.from_url(settings.redis_url)
    return _client


def _key(source: str, period: str) -> str:
    # Calendar bucket (UTC) — a new key (a fresh budget) starts
    # automatically at the period boundary, no reset job needed.
    now = datetime.now(timezone.utc)
    bucket = now.strftime("%Y-%m-%d") if period == "day" else now.strftime("%Y-%m")
    return f"quota:{source}:{bucket}"


async def try_reserve(source: str, limit: int, period: str = "month", cost: int = 1) -> bool:
    """Atomically claims `cost` against `source`'s free-tier budget for
    this period ("month" or "day" — youtube.py's quota resets daily,
    amazon.py's/tiktok.py's reset monthly) and returns whether that claim
    fits under `limit`. Call this *before* the actual API request, not
    after — an exhausted budget then costs zero real calls instead of one
    wasted one.

    Always increments, even past the limit, so a persistent
    misconfiguration (quota lowered, plan downgraded) is visible in the
    counter rather than silently capped; the return value is what callers
    actually act on. `cost` must stay the same across every call for a
    given `source` — the TTL-setup check below (`count == cost`) assumes
    it, and every current caller does pass a constant cost per source."""
    client = _get_client()
    key = _key(source, period)
    count = await client.incrby(key, cost)
    if count == cost:
        # First reservation this key has ever seen — give it a TTL so old
        # periods' counters don't accumulate in Redis forever. The next
        # period's first call creates its own key with its own fresh TTL
        # regardless.
        await client.expire(key, _TTL_SECONDS[period])
    return count <= limit
