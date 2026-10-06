"""Global keyword -> search-volume cache, in front of DataForSEO
(docs/FORECASTING_ENGINE_PLAN.md §4): "Don't allow every dashboard
request to hit DataForSEO. Instead: Scheduled jobs -> DataForSEO -> Cache
-> AI." Every caller in this service (the category-popularity rollup, and
eventually a per-product keyword refresh) goes through `get_search_volume`
rather than the connector directly, so the dedup/TTL discipline can't be
accidentally bypassed by a new call site.

TTL is 7 days — the plan doc's "weekly, all products" tier (§4); nothing
in Sprint 12 needs the pricier/rarer monthly-tier refresh yet.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.connectors.dataforseo_clickstream import DataForSeoClickstreamConnector
from app.db import keyword_search_volume, session

CACHE_TTL = timedelta(days=7)


async def get_search_volume(keywords: list[str]) -> dict[str, dict]:
    """Returns {keyword: {search_volume, search_volume_growth_pct}} for
    every keyword in `keywords` that either had a fresh cache entry or
    could be freshly fetched. A keyword missing from the returned dict
    means both the cache and (if attempted) DataForSEO had nothing —
    callers treat that as "no signal," not an error (same
    graceful-degradation instinct as everything else in this codebase)."""
    if not keywords:
        return {}

    unique_keywords = sorted(set(keywords))  # dedup within this single call too, not just across calls
    cached = await _read_cache(unique_keywords)

    now = datetime.now(timezone.utc)
    fresh = {k: v for k, v in cached.items() if v["fetched_at"] >= now - CACHE_TTL}
    misses = [k for k in unique_keywords if k not in fresh]

    if not misses:
        return {k: {"search_volume": v["search_volume"], "search_volume_growth_pct": v["search_volume_growth_pct"]} for k, v in fresh.items()}

    if not settings_enabled():
        # Connector disabled (no DataForSEO account configured yet) —
        # serve stale cache if any exists rather than nothing, and treat
        # everything else as "no signal." Never raises: a demo/test
        # environment with the connector off must still be able to run
        # the category-popularity job end-to-end.
        return {k: {"search_volume": v["search_volume"], "search_volume_growth_pct": v["search_volume_growth_pct"]} for k, v in cached.items()}

    connector = DataForSeoClickstreamConnector()
    fetched, errors = await connector.fetch_search_volume(misses)
    if fetched:
        await _write_cache(fetched)

    combined = {k: {"search_volume": v["search_volume"], "search_volume_growth_pct": v["search_volume_growth_pct"]} for k, v in fresh.items()}
    combined.update(fetched)
    return combined


async def refresh_search_volume_for(keywords: list[str]) -> dict:
    """Search volume (and its 3-month trend) for just these keywords, now, for a client's new products: the same
    cache and connector as get_search_volume, plus what it cost. A keyword with a fresh cached value is not paid for."""
    unique = sorted({" ".join(str(k).lower().split()) for k in keywords if k})[:200]
    out: dict = {"keywords": len(unique), "fetched": 0, "already_fresh": 0, "errors": [], "cost_usd": 0.0}
    if not unique:
        return out
    now = datetime.now(timezone.utc)
    cached = await _read_cache(unique)
    misses = [k for k in unique if k not in cached or cached[k]["fetched_at"] < now - CACHE_TTL]
    out["already_fresh"] = len(unique) - len(misses)
    if not misses:
        return out
    if not settings_enabled():
        out["errors"].append("DataForSEO is switched off")
        return out
    try:
        connector = DataForSeoClickstreamConnector()
    except RuntimeError as exc:
        out["errors"].append(str(exc))
        return out
    fetched, errors = await connector.fetch_search_volume(misses)
    if fetched:
        await _write_cache(fetched)
    out.update(fetched=len(fetched), errors=errors, cost_usd=round(connector.cost_usd, 4))
    return out


def settings_enabled() -> bool:
    from app.config import settings

    return settings.dataforseo_connector_enabled


async def _read_cache(keywords: list[str]) -> dict[str, dict]:
    async with session() as db:
        rows = (
            await db.execute(select(keyword_search_volume).where(keyword_search_volume.c.keyword.in_(keywords)))
        ).mappings().all()
    return {
        r["keyword"]: {
            "search_volume": r["search_volume"],
            "search_volume_growth_pct": float(r["search_volume_growth_pct"]) if r["search_volume_growth_pct"] is not None else None,
            "fetched_at": r["fetched_at"],
        }
        for r in rows
    }


async def _write_cache(fetched: dict[str, dict]) -> None:
    async with session() as db:
        stmt = pg_insert(keyword_search_volume).values(
            [
                {
                    "keyword": keyword,
                    "search_volume": data["search_volume"],
                    "search_volume_growth_pct": data["search_volume_growth_pct"],
                }
                for keyword, data in fetched.items()
            ]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["keyword"],
            set_={
                "search_volume": stmt.excluded.search_volume,
                "search_volume_growth_pct": stmt.excluded.search_volume_growth_pct,
                "fetched_at": stmt.excluded.fetched_at,
            },
        )
        await db.execute(stmt)
        await db.commit()
