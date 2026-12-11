from celery import Celery
from celery.schedules import crontab
from celery.signals import task_prerun

from app.config import settings

celery_app = Celery(
    "trend_intel",
    broker=settings.redis_url,
    backend=settings.redis_url,
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
)


@task_prerun.connect
def _name_the_llm_job(task=None, **_kwargs) -> None:
    """Each model call counts against its task's share of the daily budget (app/llm.py::LLM_JOB_SHARES): "...relevance.
    score_trend_relevance_task" -> "score_trend_relevance". Set in the task's thread, so the asyncio.run inside inherits it."""
    from app.llm import _llm_job

    _llm_job.set(task.name.rsplit(".", 1)[-1].removesuffix("_task") if task is not None else None)

# --- periodic schedule (Celery Beat) --------------------------------------
#
# Nothing ran on its own before this — every job in this codebase was
# manual-trigger-only (a smoke test calling it directly, or an admin
# clicking [Retry]), flagged as the single biggest gap in the whole
# ingestion pipeline. This is what closes it. Requires a `beat` process
# actually running (`celery -A app.worker beat` — see infra/docker-compose.yml's
# `beat` service) in addition to the worker; the worker alone does not
# read this schedule.
#
# run_ingestion_pipeline bundles ingest_signals -> detect_trends ->
# classify_trends -> dedup_trends into one call (app/tasks/detection.py) —
# an existing Sprint 3-4 design choice, not new here — so it gets one
# schedule entry rather than §32's separate per-stage frequencies
# (ingest hourly, detect hourly, dedup daily); scheduled at a pragmatic
# middle ground rather than the spec's fastest-listed cadence, since a
# full cycle now includes real network calls to Google Trends/Reddit
# once those are enabled, not just an in-process seed list.
#
# The 2h-cadence chain (map -> relevance -> opportunity -> alerts) is
# staggered 15 minutes apart within each even hour rather than fired
# simultaneously — Celery Beat gives no ordering guarantee between
# separate schedule entries, so this is a real, if imperfect, attempt at
# letting each stage finish before the next reads its output; not a
# substitute for a real dependency-aware scheduler if this becomes a
# problem at higher signal volume.
celery_app.conf.beat_schedule = {
    # Ask's knowledge index (app/tasks/knowledge.py): re-embeds only cards whose subject changed, so cheap every 30 minutes.
    "index-knowledge": {
        "task": "app.tasks.knowledge.index_knowledge_task",
        "schedule": crontab(minute="25,55"),
    },
    "run-ingestion-pipeline": {
        "task": "app.tasks.detection.run_ingestion_pipeline",
        "schedule": 1800.0,  # 30 min
    },
    "compute-lifecycle": {
        "task": "app.tasks.lifecycle.compute_lifecycle_task",
        "schedule": crontab(hour=3, minute=0),  # daily, off-peak
    },
    # Tell the collectors what the clients sell, ahead of their next run
    # (apps/ingestion-engine reads the result). Cheap, so hourly.
    "publish-client-seed-keywords": {
        "task": "app.tasks.client_keywords.publish_client_seed_keywords_task",
        "schedule": crontab(minute=5),
    },
    # The day's search phrases as a CSV in S3 for the product scraper, before its 03:00 UTC run (app/tasks/keyword_export.py).
    "export-keywords": {
        "task": "app.tasks.keyword_export.export_keywords_task",
        "schedule": crontab(minute=0, hour=2),
    },
    # Approve competitor stores by themselves, just before the list is exported (app/tasks/store_discovery.py).
    "discover-competitor-stores": {
        "task": "app.tasks.store_discovery.discover_competitor_stores_task",
        "schedule": crontab(minute=35, hour=1),
    },
    # The approved competitor stores as JSON in S3 for the product scraper, which reads them (app/tasks/store_export.py).
    "export-store-targets": {
        "task": "app.tasks.store_export.export_store_targets_task",
        "schedule": crontab(minute=5, hour=2),
    },
    # Tag news articles (collected by apps/ingestion-engine at :40 every 6 hours) with the
    # categories they are about. Hourly so a failed call is retried; a no-op when nothing is untagged.
    "classify-news": {
        "task": "app.tasks.news.classify_news_task",
        "schedule": crontab(minute=50),
    },
    "map-products-to-trends": {
        "task": "app.tasks.mapping.map_products_to_trends_task",
        "schedule": crontab(minute=0, hour="*/2"),
    },
    "score-trend-relevance": {
        "task": "app.tasks.relevance.score_trend_relevance_task",
        "schedule": crontab(minute=15, hour="*/2"),
    },
    "score-opportunities": {
        "task": "app.tasks.opportunity.score_opportunities_task",
        "schedule": crontab(minute=30, hour="*/2"),
    },
    "compute-purchase-recommendations": {
        # Addendum §42 — reads this cycle's just-computed Opportunity
        # scores (app/tasks/opportunity.py), so it's slotted after
        # score-opportunities (:30) and before evaluate-alerts (:45).
        "task": "app.tasks.purchase_recommendation.compute_purchase_recommendations_task",
        "schedule": crontab(minute=40, hour="*/2"),
    },
    "evaluate-alerts": {
        "task": "app.tasks.alerts.evaluate_alerts_task",
        "schedule": crontab(minute=45, hour="*/2"),
    },
    "send-scheduled-reports": {
        # The task itself decides per-org whether today/this hour matches
        # that org's own configured day_of_week/hour (app/tasks/reports.py)
        # — this just needs to run often enough to catch every org's slot,
        # not "weekly" itself.
        "schedule": crontab(minute=0),  # hourly
        "task": "app.tasks.reports.send_scheduled_reports_task",
    },
    "label-review-sentiment": {
        # Reads the Amazon reviews the ingestion engine queued and keeps only the counts (app/tasks/sentiment.py).
        # Hourly; with nothing queued it makes no LLM call.
        "task": "app.tasks.sentiment.label_review_sentiment_task",
        "schedule": crontab(minute=20),
    },
    "source-health-check": {
        "task": "app.tasks.sources.source_health_check_task",
        "schedule": 600.0,  # 10 min, per §32
    },
    "check-batch-jobs": {
        # Tells the platform admins when a batch job failed, did not run, or had a paid call skipped
        # (app/tasks/batch_alerts.py). Every 10 minutes: cheap (one read of the last day's job_runs).
        "task": "app.tasks.batch_alerts.check_batch_jobs_task",
        "schedule": 600.0,
    },
    "send-batch-summary": {
        # One email a day: what ran, what failed, what the paid calls cost. 12:00 UTC is 08:00 in New York.
        "task": "app.tasks.batch_alerts.send_batch_summary_task",
        "schedule": crontab(minute=0, hour=12),
    },
    "advance-scrape-jobs": {
        # On-demand scrape jobs (app/tasks/scrape_jobs.py): a new product's marketplaces read within a minute or two of adding it.
        # A no-op without SCRAPER_JOBS_URL / SCRAPER_JOBS_SECRET or with nothing queued.
        "task": "app.tasks.scrape_jobs.advance_scrape_jobs_task",
        "schedule": 15.0,
    },
    "poll-product-enrichments": {
        # DataForSEO Merchant tasks (app/tasks/product_enrichment.py) —
        # priority-2 tasks finish in ~1 minute; a no-op when nothing is pending.
        "task": "app.tasks.product_enrichment.poll_product_enrichments_task",
        "schedule": 60.0,
    },
    "snapshot-forecasts": {
        # Saves each product's next 12 weeks (app/tasks/forecasting.py) so a week can later be compared with what
        # sold. Mondays, early, before the week's restock cycle.
        "task": "app.tasks.forecasting.snapshot_forecasts_task",
        "schedule": crontab(minute=30, hour=2, day_of_week=1),
    },
    "record-upside-picks": {
        # Keeps what each client's upside list showed this week (app/tasks/upside_picks.py), for the 28-day check. Mondays, after the
        # weekend's Amazon and Best Sellers snapshots.
        "task": "app.tasks.upside_picks.record_upside_picks_task",
        "schedule": crontab(minute=0, hour=8, day_of_week=1),
    },
    "plan-stock-checks": {
        # Competitor stock (app/tasks/stock_checks.py): hourly, posts only the lookups that are due (about weekly per listing).
        "task": "app.tasks.stock_checks.plan_stock_checks_task",
        "schedule": crontab(minute=35),
    },
    "poll-stock-checks": {
        "task": "app.tasks.stock_checks.poll_stock_checks_task",
        "schedule": crontab(minute="*/2"),
    },
    "name-chart-products": {
        # A search phrase for each Best Sellers chart product (app/tasks/market_phrases.py), before the virality is worked out.
        "task": "app.tasks.market_phrases.name_chart_products_task",
        "schedule": crontab(minute=45, hour=9),
    },
    "compute-phrase-virality": {
        # The trend-strength virality formula for every client phrase (app/tasks/phrase_virality.py), read by the upside list.
        "task": "app.tasks.phrase_virality.compute_phrase_virality_task",
        "schedule": crontab(minute=15, hour=10),
    },
    "compute-market-readings": {
        # Each search phrase's daily market reading per marketplace (app/tasks/market_readings.py), 30 minutes after each scrape feed
        # read (ingestion engine, every 3 hours from 02:00 UTC), so a newly loaded day is read the same hour.
        "task": "app.tasks.market_readings.compute_market_readings_task",
        "schedule": crontab(minute=30, hour="2,5,8,11,14,17,20,23"),
    },
    "check-upside-picks": {
        # Compares the upside picks of 28+ days ago with Amazon now (app/tasks/upside_picks.py). Idempotent: each pick is checked once.
        "task": "app.tasks.upside_picks.check_upside_picks_task",
        "schedule": crontab(minute=30, hour=9),
    },
    "score-outcomes": {
        # Scores the saved forecasts and recommendations against what sold (app/tasks/outcomes.py). Idempotent:
        # only what is due and not yet scored is written, so daily is plenty.
        "task": "app.tasks.outcomes.score_outcomes_task",
        "schedule": crontab(minute=20, hour=3),
    },
    "sense-demand": {
        # Demand sensing on the clients' own products (app/tasks/demand_sensing.py): selling faster than normal, search
        # interest surging, a matched trend accelerating. Daily, after the morning's sales syncs and market-trend reads.
        "task": "app.tasks.demand_sensing.sense_demand_task",
        "schedule": crontab(minute=40, hour=6),
    },
    "evaluate-rank-events": {
        # Rank tracker alerts (app/tasks/rank_events.py): a tracked phrase's rank moved, crossed the top 10, dropped out or came back.
        # Daily, after the Amazon reads (ingestion engine) of the night; each change is kept and sent once.
        "task": "app.tasks.rank_events.evaluate_rank_events_task",
        "schedule": crontab(minute=10, hour=7),
    },
    "plan-price-checks": {
        # Competitor pricing (app/tasks/price_checks.py): posts a Google Shopping search for each
        # tracked phrase whose reading is a week old; reads the shared cache otherwise (free).
        "task": "app.tasks.price_checks.plan_price_checks_task",
        "schedule": 3600.0,
    },
    "evaluate-price-events": {
        # Competitor pricing phase 2 (app/tasks/price_events.py): compares each followed product's newest market reading
        # with the one before it and keeps what changed. Free: it only reads what the price checks above already paid for.
        "task": "app.tasks.price_events.evaluate_price_events_task",
        "schedule": crontab(minute=20),
    },
    "poll-price-checks": {
        # Collects the searches posted above (~1 minute each); a no-op when nothing is pending.
        "task": "app.tasks.price_checks.poll_price_checks_task",
        "schedule": 60.0,
    },
    "sync-shopify-orders": {
        # Sprint 13 — independent of the 2h relevance/opportunity chain
        # above (nothing in that chain reads sales_history; only
        # apps/forecasting-engine's weekly jobs do). Every 6h: order data
        # doesn't need faster freshness than a weekly forecasting cycle
        # can use, and Shopify's own leaky-bucket rate limit (the
        # connector's own docstring) rewards not polling aggressively.
        # A no-op (skipped_disabled) on every deployment that hasn't
        # configured a pilot's Shopify store — same as every other
        # off-by-default connector's periodic task.
        "task": "app.tasks.shopify_sync.sync_shopify_orders_task",
        "schedule": crontab(minute=10, hour="*/6"),
    },
    "sync-shopify-inventory": {
        # Stock on hand per SKU from each client's connected store (app/stock.py), so the Buy List does not rest on a
        # number typed once. Daily at 00:15 UTC: before the 00:40 restock run, whose rows the Monday 02:30 snapshot keeps.
        "task": "app.tasks.shopify_sync.sync_shopify_inventory_task",
        "schedule": crontab(minute=15, hour=0),
    },
}


@celery_app.task(name="app.worker.ping")
def ping() -> str:
    """Smoke-test task — confirms the worker can pick up and execute a job."""
    return "pong"


# Imported last, not at the top: these modules do `from app.worker import
# celery_app` to register their tasks against this same instance. celery_app
# already exists in this module by the time these imports run, so it isn't a
# real cycle — but importing them before celery_app is defined would be.
# client_graph is also pulled in transitively by catalog (products.py's
# CSV-upload flow triggers a graph rebuild after rows land) — listed
# explicitly anyway so this registration list stays a complete, auditable
# picture of every task module rather than relying on import side effects.
from app.tasks import alerts  # noqa: E402,F401 — registers evaluate_alerts_task
from app.tasks import batch_alerts  # noqa: E402,F401 — registers check_batch_jobs_task / send_batch_summary_task
from app.tasks import catalog  # noqa: E402,F401 — registers parse_catalog_csv
from app.tasks import client_graph  # noqa: E402,F401 — registers build_client_graph_task
from app.tasks import client_keywords  # noqa: E402,F401 — registers publish_client_seed_keywords_task
from app.tasks import keyword_export  # noqa: E402,F401 — registers export_keywords_task
from app.tasks import store_export  # noqa: E402,F401 — registers export_store_targets_task
from app.tasks import store_discovery  # noqa: E402,F401 — registers discover_competitor_stores_task
from app.tasks import detection  # noqa: E402,F401 — registers the ingestion/detection pipeline
from app.tasks import lifecycle  # noqa: E402,F401 — registers compute_lifecycle_task
from app.tasks import mapping  # noqa: E402,F401 — registers map_products_to_trends_task
from app.tasks import news  # noqa: E402,F401 — registers classify_news_task
from app.tasks import opportunity  # noqa: E402,F401 — registers score_opportunities_task
from app.tasks import forecasting  # noqa: E402,F401 — registers snapshot_forecasts_task
from app.tasks import outcomes  # noqa: E402,F401 — registers score_outcomes_task
from app.tasks import demand_sensing  # noqa: E402,F401 — registers sense_demand_task
from app.tasks import onboarding  # noqa: E402,F401 — registers run_onboarding_pipeline_task
from app.tasks import trend_cleanup  # noqa: E402,F401 — registers retire_unrelated_rising_signals_task (run on demand)
from app.tasks import price_checks  # noqa: E402,F401 — registers plan_price_checks_task / poll_price_checks_task
from app.tasks import price_events  # noqa: E402,F401 — registers evaluate_price_events_task
from app.tasks import rank_events  # noqa: E402,F401 — registers evaluate_rank_events_task
from app.tasks import product_enrichment  # noqa: E402,F401 — registers poll_product_enrichments_task
from app.tasks import scrape_jobs  # noqa: E402,F401 — registers advance_scrape_jobs_task
from app.tasks import purchase_recommendation  # noqa: E402,F401 — registers compute_purchase_recommendations_task
from app.tasks import relevance  # noqa: E402,F401 — registers score_trend_relevance_task
from app.tasks import reports  # noqa: E402,F401 — registers send_scheduled_reports_task
from app.tasks import sales  # noqa: E402,F401 — registers parse_sales_csv (Sprint 11, forecasting engine)
from app.tasks import sentiment  # noqa: E402,F401 — registers label_review_sentiment_task
from app.tasks import shopify_sync  # noqa: E402,F401 — registers sync_shopify_orders_task (Sprint 13)
from app.tasks import sources  # noqa: E402,F401 — registers source_health_check_task
from app.tasks import upside_picks  # noqa: E402,F401 — registers record_upside_picks_task
from app.tasks import phrase_virality  # noqa: E402,F401 — registers compute_phrase_virality_task
from app.tasks import market_readings  # noqa: E402,F401 — registers compute_market_readings_task
from app.tasks import stock_checks  # noqa: E402,F401 — registers plan_stock_checks_task / poll_stock_checks_task
from app.tasks import market_phrases  # noqa: E402,F401 — registers name_chart_products_task
from app.tasks import knowledge  # noqa: E402,F401 — registers index_knowledge_task (Ask's knowledge index)
