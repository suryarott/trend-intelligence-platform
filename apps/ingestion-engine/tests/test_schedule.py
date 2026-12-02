"""The collectors' cadence, pinned: Google Trends every 3 hours, DataForSEO every 6
hours, Apify once a day at 07:30 UTC. Changing one is a spend/rate-limit decision."""

from app.celery_app import celery_app


def _when(name):
    s = celery_app.conf.beat_schedule[name]["schedule"]
    return sorted(s.hour), sorted(s.minute)


def test_collector_cadence():
    assert _when("run-google-trends") == ([0, 3, 6, 9, 12, 15, 18, 21], [20])
    assert _when("run-dataforseo-keywords") == ([1, 7, 13, 19], [15])  # ~$0.09 a run
    assert _when("run-apify-social") == ([7], [30])  # pay-per-result: once a day
    assert _when("run-news") == ([0, 6, 12, 18], [40])  # free RSS, 8 requests a run
    assert _when("run-social-counters") == ([14], [0])  # daily, but it counts only the hashtags that are due (about weekly each)
    assert celery_app.conf.beat_schedule["run-social-counters"]["schedule"].day_of_week == set(range(7))


def test_the_paid_apify_best_sellers_read_is_not_scheduled():
    """The scraper's free daily charts (both markets) replaced it: apps/api app/bestsellers.py reads them first."""
    assert "run-amazon-bestsellers" not in celery_app.conf.beat_schedule
