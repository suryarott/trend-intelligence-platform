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
    # Same 30-min cadence as apps/api's run_ingestion_pipeline, so a
    # staged row is never more than ~30 min stale by the time the main
    # app's own 30-min pickup cycle looks for it.
    "run-google-trends": {"task": "app.tasks.run_google_trends", "schedule": 30 * 60},
    "run-reddit": {"task": "app.tasks.run_reddit", "schedule": 30 * 60},
    # Scraping is heavier (a real page fetch, sometimes a real browser)
    # and the whole point of a target list is that it's operator-curated,
    # not urgent breaking-news polling — a slower, gentler cadence.
    "run-scrape": {"task": "app.tasks.run_scrape", "schedule": crontab(minute=0, hour="*/2")},
    # eBay/Etsy (app/connectors/ebay.py, etsy.py) — once/day: both free
    # tiers are generous enough (eBay's application-level quota; Etsy's
    # published 10,000/day) that freshness, not quota, is the real
    # constraint, and marketplace listing data doesn't shift meaningfully
    # hour to hour the way social/trending content does.
    "run-ebay": {"task": "app.tasks.run_ebay", "schedule": crontab(minute=0, hour=6)},
    "run-etsy": {"task": "app.tasks.run_etsy", "schedule": crontab(minute=30, hour=6)},
    # YouTube (app/connectors/youtube.py) — unlike Amazon/TikTok above,
    # its quota resets *daily* (10,000 units) and one run costs only 1
    # unit (mostPopular), so freshness rather than quota is the binding
    # constraint here — a 6-hour cadence costs ~4 units/day, nowhere near
    # youtube_daily_unit_budget.
    "run-youtube": {"task": "app.tasks.run_youtube", "schedule": crontab(minute=0, hour="*/6")},
    # Keyword Planner (app/connectors/keyword_planner.py) — once/day, not
    # for quota reasons (Basic Access's own daily operation quota is far
    # higher than this connector's one call/day would ever approach) but
    # because search-volume data itself is inherently slow-moving
    # (monthly historical buckets) — there's nothing to gain from a
    # tighter cadence.
    "run-keyword-planner": {"task": "app.tasks.run_keyword_planner", "schedule": crontab(minute=0, hour=7)},
    # DataForSEO Keywords (app/connectors/dataforseo_keywords.py) — same
    # once/day cadence and same reasoning as Keyword Planner above (slow-
    # moving monthly data, nothing to gain from tighter polling); offset
    # 15 min later purely so the two don't fire in the same instant.
    "run-dataforseo-keywords": {"task": "app.tasks.run_dataforseo_keywords", "schedule": crontab(minute=15, hour=7)},
    # Apify social (app/connectors/apify_social.py) — once/day for every
    # platform in one task. Pay-per-result, so cost (not freshness) is
    # what a tighter cadence would trade against; offset from the keyword
    # connectors purely so they don't all fire in the same instant.
    "run-apify-social": {"task": "app.tasks.run_apify_social", "schedule": crontab(minute=30, hour=7)},
    # Slack (app/connectors/slack.py) — every 6 hours: the operator's own
    # team chatter is fresher signal than slow-moving keyword data, and
    # an internal app's rate limits are generous. Offset from YouTube's
    # minute-0 slot so the two don't fire together.
    "run-slack": {"task": "app.tasks.run_slack", "schedule": crontab(minute=45, hour="*/6")},
}
