"""This service's own Celery app + Beat schedule — deliberately separate
from apps/api's (app/worker.py there), operated the same way (same
tooling your team already knows), but never sharing a task queue with it.
Isolation comes from settings.redis_url pointing at a different Redis
*database index* (see app/config.py's own comment) rather than from
queue-name routing — simpler to get right, and there's no way for this
service's worker to accidentally pick up (or collide with) apps/api's
tasks even though both point at the same Redis container.
"""

from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery("ingestion_engine", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.timezone = "UTC"
# Deferred, not a top-level `import app.tasks` here — app/tasks.py itself
# does `from app.celery_app import celery_app` to register its @celery_app.
# task-decorated functions, so importing it eagerly at this module's own
# load time would be circular. `imports` tells Celery which module(s) to
# load once the worker/beat process actually starts, not at import time.
celery_app.conf.imports = ("app.tasks",)

celery_app.conf.beat_schedule = {
    # Google Trends (free, unofficial): every 3 hours (was 6 until 2026-10-04). From a
    # cloud address Google refuses about half the calls (HTTP 429; 2026-10-03: 4 of 6
    # keywords), so the extra runs are mostly retries, and they get a newly added
    # product searched within 3 hours. Signals are keyed per day, so repeats add no duplicates.
    "run-google-trends": {"task": "app.tasks.run_google_trends", "schedule": crontab(minute=20, hour="*/3")},
    # DataForSEO Keywords (app/connectors/dataforseo_keywords.py) — every 6 hours (was
    # once a day until 2026-10-04), 01:15/07:15/13:15/19:15 UTC. Its signals are
    # keyed per keyword, not per day, so it buys only keywords it has no signal for (~$0.09
    # a call) and calls nothing when there are none: a newly added product is picked up within 6 hours.
    "run-dataforseo-keywords": {"task": "app.tasks.run_dataforseo_keywords", "schedule": crontab(minute=15, hour="1,7,13,19")},
    # E-commerce news (app/connectors/news_rss.py): publishers' RSS feeds, free. Feeds change
    # a few times a day, so every 6 hours is plenty and polite (8 requests a run).
    "run-news": {"task": "app.tasks.run_news", "schedule": crontab(minute=40, hour="*/6")},
    # Apify social (app/connectors/apify_social.py) — once/day for every
    # enabled platform in one task. Pay-per-result, so cost (not
    # freshness) is what a tighter cadence would trade against.
    "run-apify-social": {"task": "app.tasks.run_apify_social", "schedule": crontab(minute=30, hour=7)},
    # The creator roster pull (app.tasks.run_apify_creator_roster) is not scheduled: run daily it could cost $10-30 a month
    # against a $19 Apify limit, and it searches creators by name. Run it by hand until it tracks known handles.
    # Hashtag counters (app/connectors/apify_counters.py): every day at 14:00 UTC, counting only the hashtags that are due (never
    # counted, or last counted 6 days ago), so each is counted about once a week and a new one has its second count 6 days after
    # its first. Growth, the series a take-off model reads, needs two counts at least 5 days apart. About $0.009 a hashtag,
    # ~$4 a month for 100 hashtags. Off unless SOCIAL_COUNTERS_ENABLED.
    "run-social-counters": {"task": "app.tasks.run_social_counters", "schedule": crontab(minute=0, hour=14)},  # not 04:00: Instagram counts came back empty at that hour
    # Amazon snapshots (app/connectors/amazon_products.py): daily at 05:00 UTC, only phrases whose last snapshot is 6 days old.
    # Off unless AMAZON_SNAPSHOTS_ENABLED; Admin -> Sources has a switch.
    "run-amazon-snapshots": {"task": "app.tasks.run_amazon_snapshots", "schedule": crontab(minute=0, hour=5)},
    "run-google-ranks": {"task": "app.tasks.run_google_ranks", "schedule": crontab(minute=0, hour=6)},  # paid: switch seeded OFF
    # Amazon reviews (app/connectors/amazon_reviews.py): daily at 05:30 UTC, after the snapshots, only phrases not read in the last 30 days.
    # The Admin switch `amazon_reviews` is seeded OFF (migration 0064), so this does nothing until an admin turns it on.
    "run-amazon-reviews": {"task": "app.tasks.run_amazon_reviews", "schedule": crontab(minute=30, hour=5)},
    # Amazon Best Sellers charts through Apify (app/connectors/amazon_bestsellers.py, US only): not scheduled since 2026-12-02. The product
    # scraper reads the same charts daily for both markets, free, and apps/api app/bestsellers.py reads those first. The task stays runnable by
    # hand until a week of scraper charts has replaced it; then the connector goes.
    # Creator tracking (app/connectors/creator_tracking.py): daily at 15:00 UTC, only the approved creators read 6+ days ago, so each about
    # weekly. Off unless CREATOR_TRACKING_ENABLED. Not 04:00: Instagram counts failed at that hour (see run-social-counters).
    "run-creator-tracking": {"task": "app.tasks.run_creator_tracking", "schedule": crontab(minute=0, hour=15)},
    # Meta Ad Library (app/connectors/meta_ad_library.py): daily at 08:00 UTC, only phrases whose last search is 6 days old.
    "run-meta-ads": {"task": "app.tasks.run_meta_ads", "schedule": crontab(minute=0, hour=8)},
    # Flipkart category listings (app/connectors/flipkart.py): daily at 04:15 UTC (09:45 IST), only categories read 6+ days ago, so each about
    # weekly. India only; off unless FLIPKART_COLLECTOR_ENABLED, and the Admin switch `flipkart` is seeded OFF (migration 0095).
    "run-flipkart-listings": {"task": "app.tasks.run_flipkart_listings", "schedule": crontab(minute=15, hour=4)},
    # The product scraper's daily feed (app/connectors/scrape_feed.py): every 3 hours from 11:00 UTC. The scraper runs its adapters one after
    # another from 04:30 New York time (09:30 UTC); the slow ones (Best Sellers product pages, search) publish hours later, so one read at 11:00
    # left them for the next day. Re-reading is idempotent (rows are unique per capture) and costs only S3 GETs of the last 3 days.
    # Off unless SCRAPE_FEED_ENABLED; the Admin switch `scrape_feed` is seeded OFF (migration 0096).
    "run-scrape-feed": {"task": "app.tasks.run_scrape_feed", "schedule": crontab(minute=0, hour="2,5,8,11,14,17,20,23")},
}
