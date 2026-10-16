"""Sprint 12 (docs/FORECASTING_ENGINE_PLAN.md) adds the two real jobs this
service exists for. `run_category_popularity_task` must run before
`run_demand_signal_task` in the beat schedule (app/celery_app.py) — the
Demand Signal job's category-level cold-start fallback reads whatever
category_demand_signals row this week's rollup just wrote, and both jobs
pull from the same DataForSEO keyword cache (app/keyword_cache.py), so
running popularity first also means the Demand Signal job's own
category-keyword lookups are warm cache hits, not a second paid call for
the same keywords.
"""

import asyncio

from app.celery_app import celery_app
from app.jobs.category_popularity import run_category_popularity_rollup_sync
from app.jobs.demand_signal import run_demand_signal_computation_sync
from app.jobs.forecast_outcomes import run_forecast_outcomes_tracking_sync
from app.jobs.market_trend_refresh import refresh_market_trends_for_sync, run_market_trend_refresh_sync
from app.keyword_cache import refresh_search_volume_for
from app.jobs.product_keyword_refresh import run_product_keyword_refresh_sync
from app.jobs.seasonal_outlook_refresh import run_seasonal_outlook_refresh_sync
from app.jobs.keyword_dynamics_refresh import run_keyword_dynamics_refresh_sync


@celery_app.task(name="app.tasks.ping")
def ping() -> str:
    """Smoke-test task — confirms the worker can pick up and execute a job,
    same purpose as apps/api's app/worker.py::ping."""
    return "pong"


@celery_app.task(name="app.tasks.run_market_trend_refresh")
def run_market_trend_refresh() -> dict:
    return run_market_trend_refresh_sync()


@celery_app.task(name="app.tasks.run_market_trend_refresh_for")
def run_market_trend_refresh_for(keywords: list[str], max_cost_usd: float = 0.5) -> dict:
    """Called by apps/api when a client uploads products: the Google Trends curve for just those keywords, now."""
    return refresh_market_trends_for_sync(keywords, float(max_cost_usd))


@celery_app.task(name="app.tasks.run_search_volume_for")
def run_search_volume_for(keywords: list[str]) -> dict:
    """Called by apps/api when a client uploads products: search volume and its trend for just those keywords, now."""
    return asyncio.run(refresh_search_volume_for(list(keywords or [])))


@celery_app.task(name="app.tasks.run_product_keyword_refresh")
def run_product_keyword_refresh() -> dict:
    return run_product_keyword_refresh_sync()


@celery_app.task(name="app.tasks.run_seasonal_outlook_refresh")
def run_seasonal_outlook_refresh() -> dict:
    return run_seasonal_outlook_refresh_sync()


@celery_app.task(name="app.tasks.run_keyword_dynamics_refresh")
def run_keyword_dynamics_refresh() -> dict:
    return run_keyword_dynamics_refresh_sync()


@celery_app.task(name="app.tasks.run_category_popularity")
def run_category_popularity() -> dict:
    return run_category_popularity_rollup_sync()


@celery_app.task(name="app.tasks.run_demand_signal")
def run_demand_signal() -> dict:
    return run_demand_signal_computation_sync()


@celery_app.task(name="app.tasks.run_forecast_outcomes")
def run_forecast_outcomes() -> dict:
    return run_forecast_outcomes_tracking_sync()
