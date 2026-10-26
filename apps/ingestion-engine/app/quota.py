"""Request budget guard for connectors whose plans cap total requests at
a number small enough that a bug or an over-eager beat schedule could burn
the whole budget in one run. Same "bounded, explicit budget" reasoning the
architecture doc's NFR1 Cost Governor applies to LLM spend, applied here
to a different metered resource.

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

_TTL_SECONDS = {"month": 35 * 24 * 3600, "day": 2 * 24 * 3600}  # comfortably past the bucket's own length


def _key(source: str, period: str) -> str:
    # Calendar bucket (UTC) — a new key (a fresh budget) starts
    # automatically at the period boundary, no reset job needed.
    now = datetime.now(timezone.utc)
    bucket = now.strftime("%Y-%m-%d") if period == "day" else now.strftime("%Y-%m")
    return f"quota:{source}:{bucket}"


async def try_reserve(source: str, limit: int, period: str = "month", cost: int = 1) -> bool:
    """Atomically claims `cost` against `source`'s free-tier budget for
    this period ("month" or "day" — e.g. a daily keyword budget,
    amazon.py's/tiktok.py's reset monthly) and returns whether that claim
    fits under `limit`. Call this *before* the actual API request, not
    after — an exhausted budget then costs zero real calls instead of one
    wasted one.

    Always increments, even past the limit, so a persistent
    misconfiguration (quota lowered, plan downgraded) is visible in the
    counter rather than silently capped; the return value is what callers
    actually act on. `cost` must stay the same across every call for a
    given `source` — the TTL-setup check below (`count == cost`) assumes
    it, and every current caller does pass a constant cost per source.

    A fresh client per call, not a cached module-level one — the sibling
    apps/forecasting-engine/app/quota.py (copied from this file) hit
    "Future attached to a different loop" running two of its Celery tasks
    back-to-back in the same worker process, since a cached client binds
    to whichever asyncio event loop first touched it and every task here
    runs inside its own asyncio.run(). Same latent bug here — this
    module's connectors run as separate Celery
    tasks too, just never happened to be exercised twice in one process
    before. A quota check is once per connector run, not a hot path, so a
    fresh connection each time costs nothing worth optimizing for."""
    client = redis.from_url(settings.redis_url)
    try:
        key = _key(source, period)
        count = await client.incrby(key, cost)
        if count == cost:
            # First reservation this key has ever seen — give it a TTL so
            # old periods' counters don't accumulate in Redis forever. The
            # next period's first call creates its own key with its own
            # fresh TTL regardless.
            await client.expire(key, _TTL_SECONDS[period])
        return count <= limit
    finally:
        await client.aclose()


async def release(source: str, cost: int, period: str = "month") -> None:
    """Gives back a claim that was refused or not spent (a variable-cost caller, e.g. Firecrawl: a refused page or a cached copy that
    cost nothing), so it does not count against the rest of the period."""
    if cost <= 0:
        return
    client = redis.from_url(settings.redis_url)
    try:
        await client.decrby(_key(source, period), cost)
    finally:
        await client.aclose()


def _done_key(source: str) -> str:
    return f"done:{source}:{datetime.now(timezone.utc).strftime('%Y-%m-%d')}"


async def done_today(source: str) -> set[str]:
    """The members already collected today (UTC) for `source`."""
    client = redis.from_url(settings.redis_url)
    try:
        return {m.decode() if isinstance(m, bytes) else m for m in await client.smembers(_done_key(source))}
    finally:
        await client.aclose()


async def mark_done(source: str, member: str) -> None:
    client = redis.from_url(settings.redis_url)
    try:
        key = _done_key(source)
        await client.sadd(key, member)
        await client.expire(key, _TTL_SECONDS["day"])
    finally:
        await client.aclose()

