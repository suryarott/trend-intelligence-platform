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
    # Scraping is heavier (a real page fetch, sometimes a real browser)
    # and the whole point of a target list is that it's operator-curated,
    # not urgent breaking-news polling — a slower, gentler cadence.
    # (added below only when SCRAPE_CONNECTOR_ENABLED: off by default, see app/config.py)
    # DataForSEO Keywords (app/connectors/dataforseo_keywords.py) — every 6 hours (was
    # once a day until 2026-10-04), 01:15/07:15/13:15/19:15 UTC. Costs ~$0.09 a run. Its
    # signals are keyed per keyword, not per day, so a repeat run adds nothing for a
    # keyword already seen: the extra runs only pick up newly added products sooner.
    "run-dataforseo-keywords": {"task": "app.tasks.run_dataforseo_keywords", "schedule": crontab(minute=15, hour="1,7,13,19")},
    # E-commerce news (app/connectors/news_rss.py): publishers' RSS feeds, free. Feeds change
    # a few times a day, so every 6 hours is plenty and polite (8 requests a run).
    "run-news": {"task": "app.tasks.run_news", "schedule": crontab(minute=40, hour="*/6")},
    # Apify social (app/connectors/apify_social.py) — once/day for every
    # enabled platform in one task. Pay-per-result, so cost (not
    # freshness) is what a tighter cadence would trade against.
    "run-apify-social": {"task": "app.tasks.run_apify_social", "schedule": crontab(minute=30, hour=7)},
    # Weekly hashtag counters (app/connectors/apify_counters.py): Tuesday 04:00 UTC. One snapshot a
    # week is the series a growth / take-off model reads; about $0.009 a hashtag, so ~$4 a month for
    # 100 hashtags. Off unless SOCIAL_COUNTERS_ENABLED.
    "run-social-counters": {"task": "app.tasks.run_social_counters", "schedule": crontab(minute=0, hour=4, day_of_week=2)},
}

if settings.scrape_connector_enabled:
    celery_app.conf.beat_schedule["run-scrape"] = {"task": "app.tasks.run_scrape", "schedule": crontab(minute=0, hour="*/2")}
