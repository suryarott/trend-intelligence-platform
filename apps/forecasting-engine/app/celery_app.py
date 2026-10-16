"""This service's own Celery app + Beat schedule — same isolation
reasoning as apps/ingestion-engine/app/celery_app.py: settings.redis_url
points at its own Redis *database index* (2), so this service's
worker/beat can never collide with apps/api's (index 0) or
apps/ingestion-engine's (index 1) tasks, even though all three share one
Redis container.

Sprint 11 shipped only `ping` — a smoke-test task proving the
worker/beat/Redis/docker-compose wiring works end-to-end, same pattern as
apps/api's own app/worker.py::ping. Sprint 12 adds the real jobs: the
weekly category-popularity rollup and the Phase-1 Demand Signal
computation (§3.2/§3.3), staggered 30 minutes apart so the latter's
category-level fallback and category-keyword cache lookups see this same
week's freshly-computed data, not last week's.
"""

from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery("forecasting_engine", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.timezone = "UTC"
# Deferred, not a top-level `import app.tasks` — same reasoning as
# apps/ingestion-engine/app/celery_app.py: app/tasks.py itself does
# `from app.celery_app import celery_app` to register its tasks, so
# importing it eagerly here would be circular.
celery_app.conf.imports = ("app.tasks",)

celery_app.conf.beat_schedule = {
    # Sprint 11 placeholder — proves the beat/worker pipeline is wired
    # before any real job exists to schedule. Every 5 minutes: cheap
    # enough to run always, frequent enough to notice quickly if the
    # worker/beat containers aren't actually talking to each other.
    "ping": {"task": "app.tasks.ping", "schedule": crontab(minute="*/5")},
    # §4 — the per-product DataForSEO refresh, one batched call for every
    # product name platform-wide (app/jobs/product_keyword_refresh.py).
    # Runs first so category-popularity and demand-signal both see a warm
    # keyword cache rather than each paying for their own overlapping
    # misses — same "run the shared-cache producer first" reasoning this
    # module's docstring already gives for category-popularity vs.
    # demand-signal below.
    # Google Trends reading per product keyword: the product page's curve, and
    # opportunity ranking and restock sizing in apps/api. Every 6 hours so a product a
    # client adds today gets its curve within hours instead of waiting for Monday; the job
    # only fetches keywords with no fresh reading (about one a week each), so most runs
    # cost nothing. The API's 2h scoring chain reads whatever is there.
    "run-market-trend-refresh": {
        "task": "app.tasks.run_market_trend_refresh",
        "schedule": crontab(minute=0, hour="1,7,13,19"),
    },
    "run-product-keyword-refresh": {
        "task": "app.tasks.run_product_keyword_refresh",
        "schedule": crontab(minute=30, hour=1, day_of_week=1),
    },
    # The seasonal outlook (docs/SEARCH_DEMAND_MODEL_REPORT.md): monthly history for every tracked keyword, mid-month, once Google's
    # previous month has usually landed. About 3 cents for 100 keywords.
    "run-seasonal-outlook-refresh": {
        "task": "app.tasks.run_seasonal_outlook_refresh",
        "schedule": crontab(minute=30, hour=3, day_of_month=16),
    },
    # Keyword dynamics (app/jobs/keyword_dynamics_refresh.py): Google and Amazon secondary keywords per client phrase, with Bing ad clicks.
    # Weekly, Monday after the API's hourly phrase list is fresh. About $1.90 a week for 43 phrases; off unless KEYWORD_DYNAMICS_ENABLED.
    "run-keyword-dynamics-refresh": {
        "task": "app.tasks.run_keyword_dynamics_refresh",
        "schedule": crontab(minute=0, hour=4, day_of_week=1),
    },
    # §3.3/§4 — weekly, matching the plan doc's own "weekly, all products"
    # DataForSEO refresh tier. Monday, not because any day is special, but
    # so a fixed, predictable day is easy to reason about when debugging a
    # missed run.
    "run-category-popularity": {
        "task": "app.tasks.run_category_popularity",
        "schedule": crontab(minute=0, hour=2, day_of_week=1),
    },
    # 30 minutes after category popularity — see this module's own
    # docstring for why the ordering matters.
    "run-demand-signal": {
        "task": "app.tasks.run_demand_signal",
        "schedule": crontab(minute=30, hour=2, day_of_week=1),
    },
    # Sprint 13 — another 30 minutes after Demand Signal, so this run's
    # data-sufficiency check and forecast_outcomes writes are comparing
    # against signals this same week's job just computed, not last
    # week's stale ones.
    "run-forecast-outcomes": {
        "task": "app.tasks.run_forecast_outcomes",
        "schedule": crontab(minute=0, hour=3, day_of_week=1),
    },
}
