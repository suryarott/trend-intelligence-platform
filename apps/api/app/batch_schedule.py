"""When each scheduled batch job is supposed to run, so a job that stops running can be noticed and Admin Monitoring can say
"runs every 6 hours".

The cadences below are copied from the three beat schedules (apps/api/app/worker.py, apps/ingestion-engine/app/celery_app.py,
apps/forecasting-engine/app/celery_app.py); tests/test_batch_alerts.py fails when a job name recorded in job_runs by the code is in neither
SCHEDULE nor UNSCHEDULED, so a new job cannot be forgotten.

`alert_after_hours` is how long a job may go without ANY run (ok or failed) before it counts as missed. A job that ran and failed is a
failure alert, not a missed one. The numbers are generous (about 2 to 4 intervals) so a slow run or a restart does not page anyone: they are
a choice, not a measurement.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cadence:
    every: str  # for people: "every 6 hours"
    alert_after_hours: float
    silent_when_off: bool = False  # a collector that is switched off writes no row at all, so a long silence may be on purpose


SCHEDULE: dict[str, Cadence] = {
    # apps/api: the ingestion chain runs every 30 minutes and records one row per stage
    "ingest_signals": Cadence("every 30 minutes", 2),
    "detect_trends": Cadence("every 30 minutes", 2),
    "classify_trends": Cadence("every 30 minutes", 2),
    "dedup_trends": Cadence("every 30 minutes", 2),
    "source_health_check": Cadence("every 10 minutes", 1),
    "index_knowledge": Cadence("every 30 minutes", 2),  # Ask's knowledge index (app/tasks/knowledge.py)
    "check_batch_jobs": Cadence("every 10 minutes", 1),
    "publish_client_seed_keywords": Cadence("every hour", 3),
    "classify_news": Cadence("every hour", 3),
    "label_review_sentiment": Cadence("every hour", 3),
    "plan_price_checks": Cadence("every hour", 3),
    "evaluate_price_events": Cadence("every hour", 3),
    "send_scheduled_reports": Cadence("every hour", 3),
    "map_products_to_trends": Cadence("every 2 hours", 6),
    "score_trend_relevance": Cadence("every 2 hours", 6),
    "score_opportunities": Cadence("every 2 hours", 6),
    "compute_purchase_recommendations": Cadence("every 2 hours", 6),
    "evaluate_alerts": Cadence("every 2 hours", 6),
    "compute_lifecycle": Cadence("daily", 36),
    "export_keywords": Cadence("daily", 36),
    "discover_competitor_stores": Cadence("daily", 36, silent_when_off=True),
    "export_store_targets": Cadence("daily", 36),  # the approved competitor stores for the product scraper
    "score_outcomes": Cadence("daily", 36),
    "sense_demand": Cadence("daily", 36),
    "evaluate_rank_events": Cadence("daily", 36),
    "send_batch_summary": Cadence("daily", 36),
    "snapshot_forecasts": Cadence("weekly", 8 * 24),
    "record_upside_picks": Cadence("weekly", 8 * 24),
    "check_upside_picks": Cadence("daily", 36),
    "compute_phrase_virality": Cadence("daily", 36),
    "compute_market_readings": Cadence("every 3 hours", 9),
    "name_chart_products": Cadence("daily", 36),
    "plan_stock_checks": Cadence("every hour", 3),
    "sync_shopify_inventory": Cadence("daily", 36),
    # apps/forecasting-engine
    "market_trend_refresh": Cadence("every 6 hours", 14),
    "product_keyword_refresh": Cadence("weekly", 8 * 24),
    "seasonal_outlook_refresh": Cadence("monthly (the 16th)", 45 * 24),
    "keyword_dynamics_refresh": Cadence("weekly", 8 * 24),
    "category_popularity_rollup": Cadence("weekly", 8 * 24),
    "demand_signal_computation": Cadence("weekly", 8 * 24),
    "forecast_outcomes_tracking": Cadence("weekly", 8 * 24),
    # apps/ingestion-engine collectors (nothing is written while a collector is off)
    "collect_google_trends": Cadence("every 3 hours", 9, silent_when_off=True),
    "collect_dataforseo_keywords": Cadence("every 6 hours", 14, silent_when_off=True),
    "collect_news": Cadence("every 6 hours", 14, silent_when_off=True),
    "collect_apify_social": Cadence("daily", 36, silent_when_off=True),
    "collect_creator_tracking": Cadence("daily", 36, silent_when_off=True),
    "collect_social_counters": Cadence("daily", 36, silent_when_off=True),
    "collect_amazon_snapshots": Cadence("daily", 36, silent_when_off=True),
    "collect_google_ranks": Cadence("daily", 36, silent_when_off=True),  # the Google rank tracker, paid: off until switched on
    "collect_amazon_reviews": Cadence("daily", 36, silent_when_off=True),
    "collect_flipkart_listings": Cadence("daily", 36, silent_when_off=True),
    "collect_meta_ads": Cadence("daily", 36, silent_when_off=True),
    "collect_scrape_feed": Cadence("every 3 hours", 9, silent_when_off=True),  # the product scraper's feed, off until switched on
}

# Recorded in job_runs but not on a schedule worth watching: started by a person or an upload, or pollers that run every minute and
# write a row each time (about 1,400 a day each), which Admin Monitoring and the daily summary leave out unless they fail.
UNSCHEDULED = {
    "build_client_graph", "market_trend_refresh_for_keywords", "onboarding_pipeline", "retire_unrelated_rising_signals", "regroup_incoherent_trends", "retire_previous_market_trends",
    "llm_daily_limit",  # not a job: a failed row app/llm.py writes the first time a day the LLM call limit refuses a call
    "collect_amazon_bestsellers",  # Apify Best Sellers, unscheduled 2026-12-02: the scraper's charts replaced it; runnable by hand
    "collect_for_client_keywords", "collect_social_for_client_keywords", "collect_apify_creator_roster", "sync_shopify_orders", "poll_price_checks", "poll_product_enrichments", "poll_stock_checks",
}
POLLERS = {"poll_price_checks", "poll_product_enrichments", "poll_stock_checks"}
