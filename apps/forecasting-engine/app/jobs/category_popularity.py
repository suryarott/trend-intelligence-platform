"""Weekly category-popularity rollup (docs/FORECASTING_ENGINE_PLAN.md
§3.3) — "a simpler, separate rollup, not a model": combine the trend
engine's own trend_metrics velocity for every trend tagged with a
category, with DataForSEO search-volume growth for that category's
representative keyword set, into one `category_demand_signals` row per
category per run.

This is the §2 cold-start fallback's level 2 target — a product with no
active trend mapping falls back to its category's popularity here rather
than showing nothing.

Append-only, same convention as TrendRelevanceScore (module docstring,
apps/api/app/models.py): a new row every run, never an update-in-place;
"current" means "most recent computed_at for that category."
"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.category_keywords import CATEGORY_KEYWORDS, keywords_for_category
from app.db import category_demand_signals, session, trend_metrics, trends
from app.jobs import track_job
from app.keyword_cache import get_search_volume

# [ASSUMPTION] — velocity has no established 0-100 scale anywhere else in
# this codebase (it's an unbounded signals-per-day delta, used internally
# only as a sign/threshold check by compute_lifecycle). This linear map
# (50 = neutral, +/-10 velocity swings the score by +/-100) is a starting
# hypothesis to calibrate with pilot data, same caveat as every other
# scoring constant in this codebase.
VELOCITY_TO_SCORE_SLOPE = 10.0

# [ASSUMPTION] — same reasoning, for search-volume growth: 0% growth is
# neutral (50), +/-50% growth saturates the score to 100/0.
GROWTH_PCT_TO_SCORE_SLOPE = 1.0


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, value))


async def _trend_velocity_contribution(category: str) -> float | None:
    async with session() as db:
        matching_trend_ids = (
            await db.execute(select(trends.c.id).where(trends.c.category.contains([category])))
        ).scalars().all()
        if not matching_trend_ids:
            return None

        rows = (
            await db.execute(
                select(trend_metrics.c.trend_id, trend_metrics.c.period_date, trend_metrics.c.velocity).where(
                    trend_metrics.c.trend_id.in_(matching_trend_ids)
                )
            )
        ).all()

    if not rows:
        return None

    # Most recent period_date's velocity per trend — trend_metrics has no
    # ORM relationship to lean on here (this service's db.py is
    # deliberately thin, see its own docstring), so this groups in Python
    # rather than a window-function query.
    latest_by_trend: dict = {}
    for trend_id, period_date, velocity in rows:
        if trend_id not in latest_by_trend or period_date > latest_by_trend[trend_id][0]:
            latest_by_trend[trend_id] = (period_date, velocity)

    velocities = [float(v) for _, v in latest_by_trend.values() if v is not None]
    if not velocities:
        return None
    avg_velocity = sum(velocities) / len(velocities)
    return _clamp(50 + avg_velocity * VELOCITY_TO_SCORE_SLOPE)


def _search_volume_contribution(category: str, volumes: dict[str, dict]) -> float | None:
    keywords = keywords_for_category(category)
    growth_values = [
        volumes[k]["search_volume_growth_pct"]
        for k in keywords
        if k in volumes and volumes[k]["search_volume_growth_pct"] is not None
    ]
    if not growth_values:
        return None
    avg_growth = sum(growth_values) / len(growth_values)
    return _clamp(50 + avg_growth * GROWTH_PCT_TO_SCORE_SLOPE)


async def _compute_category(category: str, volumes: dict[str, dict]) -> dict:
    trend_contribution = await _trend_velocity_contribution(category)
    search_contribution = _search_volume_contribution(category, volumes)

    contributions = [c for c in (trend_contribution, search_contribution) if c is not None]
    popularity_score = _clamp(sum(contributions) / len(contributions)) if contributions else None

    async with session() as db:
        await db.execute(
            category_demand_signals.insert().values(
                category=category,
                popularity_score=popularity_score,
                trend_velocity_contribution=trend_contribution,
                search_volume_contribution=search_contribution,
            )
        )
        await db.commit()

    return {
        "category": category,
        "popularity_score": popularity_score,
        "trend_velocity_contribution": trend_contribution,
        "search_volume_contribution": search_contribution,
    }


@track_job("category_popularity_rollup")
async def run_category_popularity_rollup() -> dict:
    # §4's "always request max batch size": every category's representative
    # keywords, deduped, in ONE get_search_volume() call — this is what
    # actually lets the connector's 1000-keyword-per-task batching pay off.
    # The previous version called get_search_volume() once per category
    # (~9 separate DataForSEO tasks for ~30 total keywords, each billed at
    # the same flat $0.012/task regardless of how few keywords it carries)
    # instead of the one task this whole taxonomy fits in comfortably.
    all_keywords = sorted({kw for keywords in CATEGORY_KEYWORDS.values() for kw in keywords})
    volumes = await get_search_volume(all_keywords)

    results = [await _compute_category(category, volumes) for category in CATEGORY_KEYWORDS]
    return {"categories_computed": len(results), "keywords_requested": len(all_keywords), "results": results}


def run_category_popularity_rollup_sync() -> dict:
    return asyncio.run(run_category_popularity_rollup())
