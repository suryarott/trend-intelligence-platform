"""DB-backed tests (skipped unless TEST_ADMIN_DATABASE_URL points at a
throwaway *_ci/*_test database with apps/api's migrations applied; CI sets
it). The code under test connects as app_ingestion via DATABASE_URL."""

import asyncio
import os
import uuid

import asyncpg
import pytest

from app import db
from app.config import settings

ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


def _db_name(url):
    return url.rsplit("/", 1)[-1].split("?", 1)[0]


pytestmark = pytest.mark.skipif(not ADMIN_DSN, reason="TEST_ADMIN_DATABASE_URL not set — DB tests skipped")


@pytest.fixture(autouse=True)
def _refuse_real_databases():
    for url in (settings.database_url, ADMIN_DSN):
        if not _db_name(url).endswith(("_ci", "_test")):
            pytest.fail(f"Refusing to run against {_db_name(url)!r}: use a throwaway *_ci/*_test database")


def _admin(sql, *args):
    async def run():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await conn.execute(sql, *args)
        finally:
            await conn.close()

    return asyncio.run(run())


def test_repeated_task_runs_in_one_process():
    """Each Celery task body runs under its own asyncio.run(). With the old
    pooled engine the second run failed with 'attached to a different loop'
    (seen live on run_scrape); NullPool fixes it. Also checks inserted
    counts exclude duplicates."""
    source = f"test_{uuid.uuid4().hex[:8]}"
    rows = [{"source": source, "external_id": f"{source}-{i}", "raw_text": "x", "engagement": 1} for i in range(3)]
    try:
        assert asyncio.run(db.insert_raw_signals(rows)) == 3
        assert asyncio.run(db.insert_raw_signals(rows)) == 0
        extra = {"source": source, "external_id": f"{source}-new", "raw_text": "y", "url": "https://example.org/p",
                 "metrics": {"likes": 2}}
        assert asyncio.run(db.insert_raw_signals(rows + [extra])) == 1
    finally:
        _admin("DELETE FROM staged_raw_signals WHERE source = $1", source)


def test_admin_toggle_is_read_through_the_ingestion_role():
    _admin("UPDATE trend_sources SET enabled = true WHERE name = 'apify_reddit'")
    _admin("UPDATE trend_sources SET enabled = false WHERE name = 'apify_tiktok'")
    try:
        allowed = asyncio.run(db.enabled_in_admin(["apify_reddit", "apify_tiktok", "no_such_source"]))
        assert allowed == {"apify_reddit", "no_such_source"}  # unknown sources fail open
        assert asyncio.run(db.is_enabled_in_admin("apify_tiktok")) is False
    finally:
        _admin("UPDATE trend_sources SET enabled = false WHERE name IN ('apify_reddit', 'apify_tiktok')")


def test_toggle_can_be_ignored_by_config(monkeypatch):
    monkeypatch.setattr(settings, "respect_admin_source_toggle", False)
    assert asyncio.run(db.enabled_in_admin(["apify_tiktok"])) == {"apify_tiktok"}


def test_keyword_volume_signals_known_finds_the_phrases_that_already_have_theirs():
    tag = uuid.uuid4().hex[:6]
    have, other_source, new = f"yoga mat {tag}", f"cork mat {tag}", f"dog bed {tag}"
    _admin(
        "INSERT INTO staged_raw_signals (source, external_id, raw_text) VALUES ('dataforseo_keywords', $1, 'x'), ('google_trends', $2, 'y')",
        f"keyword-{have}", f"keyword-{other_source}",
    )
    try:
        # only a dataforseo_keywords signal counts (another source's id does not), and an unknown phrase is absent
        assert asyncio.run(db.keyword_volume_signals_known([have, other_source, new])) == {have}
        assert asyncio.run(db.keyword_volume_signals_known([])) == set()
    finally:
        _admin("DELETE FROM staged_raw_signals WHERE external_id = ANY($1)", [f"keyword-{have}", f"keyword-{other_source}"])


def test_amazon_snapshots_are_stored_once_per_day_phrase_and_asin_and_the_newest_date_is_found():
    from datetime import date, timedelta

    phrase = f"yoga mat {uuid.uuid4().hex[:6]}"
    today = date.today()
    row = lambda day, asin: {"captured_on": day, "phrase": phrase, "asin": asin, "rank": 1, "title": "t", "price": 9.99, "rating": 4.5, "reviews": 10,  # noqa: E731
                             "bought_past_month": 1000, "best_seller": False, "amazon_choice": False}
    try:
        assert asyncio.run(db.insert_amazon_snapshots([row(today - timedelta(days=7), "B1"), row(today, "B1"), row(today, "B2")])) == 3
        assert asyncio.run(db.insert_amazon_snapshots([row(today, "B1")])) == 0  # a retry adds nothing
        assert asyncio.run(db.amazon_snapshot_dates([phrase, "never searched"])) == {phrase: today}
        assert asyncio.run(db.insert_amazon_snapshots([])) == 0
    finally:
        _admin("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)


def test_the_engine_reads_the_admin_switch_and_a_missing_row_counts_as_on():
    try:
        assert asyncio.run(db.switch_is_on("amazon_snapshots")) is True  # seeded on by the migration
        _admin("UPDATE platform_switches SET enabled = false WHERE name = 'amazon_snapshots'")
        assert asyncio.run(db.switch_is_on("amazon_snapshots")) is False
        assert asyncio.run(db.switch_is_on("no_such_switch")) is True
    finally:
        _admin("UPDATE platform_switches SET enabled = true WHERE name = 'amazon_snapshots'")
