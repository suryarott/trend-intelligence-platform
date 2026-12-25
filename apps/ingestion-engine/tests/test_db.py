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


def _admin_val(sql, *args):
    async def run():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            return await conn.fetchval(sql, *args)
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


def test_a_day_of_signals_over_postgres_32767_value_limit_is_written_in_batches():
    """The scraper's signals file of 2026-11-11 (~10,000 rows, 12 values each) failed the whole feed read in one INSERT."""
    source = f"test_{uuid.uuid4().hex[:8]}"
    rows = [{"source": source, "external_id": f"{source}-{i}", "raw_text": "x", "url": "https://example.org/p",
             "metrics": {"rank": i}} for i in range(3500)]  # 42,000 values
    try:
        assert asyncio.run(db.insert_raw_signals(rows)) == 3500
        assert asyncio.run(db.insert_raw_signals(rows)) == 0  # every batch still skips what's there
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
                             "bought_past_month": 1000, "best_seller": False, "amazon_choice": False, "special_offers": ["Save 7%"]}
    try:
        assert asyncio.run(db.insert_amazon_snapshots([row(today - timedelta(days=7), "B1"), row(today, "B1"), row(today, "B2")])) == 3
        assert _admin("UPDATE amazon_listing_snapshots SET rank = rank WHERE phrase = $1 AND special_offers = $2", phrase, ["Save 7%"]) == "UPDATE 3"  # deal labels kept
        assert asyncio.run(db.insert_amazon_snapshots([row(today, "B1")])) == 0  # a retry adds nothing
        assert asyncio.run(db.amazon_snapshot_dates([phrase, "never searched"])) == {phrase: today}
        assert asyncio.run(db.insert_amazon_snapshots([])) == 0
        # a day of 5-page amazon.in searches: more rows than one statement takes (32,767 values) still all go in
        assert asyncio.run(db.insert_amazon_snapshots([row(today - timedelta(days=1), f"C{i}") for i in range(3000)])) == 3000
    finally:
        _admin("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)


def test_a_day_of_amazon_listings_over_postgres_32767_value_limit_is_written_in_batches():
    """A day of amazon.in search results (~2,900 rows, 15 values each) failed every India feed read from 2026-12-01."""
    from datetime import date

    phrase = f"saree {uuid.uuid4().hex[:6]}"
    rows = [{"captured_on": date.today(), "phrase": phrase, "asin": f"B{i:09d}", "rank": i, "organic_rank": i, "title": "t", "price": 9.99,
             "rating": 4.5, "reviews": 10, "bought_past_month": 100, "best_seller": False, "amazon_choice": False, "special_offers": [],
             "image_url": None} for i in range(3000)]  # 45,000 values with the id
    try:
        assert asyncio.run(db.insert_amazon_snapshots(rows)) == 3000
        assert asyncio.run(db.insert_amazon_snapshots(rows)) == 0  # every batch still skips what's there
    finally:
        _admin("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)


def test_meta_ad_searches_and_ads_are_stored_once_per_capture_and_the_newest_search_is_found_per_country():
    from datetime import date, timedelta

    phrase = f"cat litter {uuid.uuid4().hex[:6]}"
    today = date.today()
    search = lambda day, country: {"captured_on": day, "country": country, "phrase": phrase, "ads_returned": 1, "reported_total": None}  # noqa: E731
    ad = {"captured_on": today, "country": "US", "phrase": phrase, "ad_id": "1", "page_id": "p1", "page_name": "Brand A", "started_on": today,
          "platforms": ["FACEBOOK"]}
    try:
        assert asyncio.run(db.insert_meta_ad_searches([search(today - timedelta(days=7), "US"), search(today, "US"), search(today - timedelta(days=1), "IN")])) == 3
        assert asyncio.run(db.insert_meta_ad_searches([search(today, "US")])) == 0  # a retry adds nothing
        assert asyncio.run(db.insert_meta_ads([ad, ad])) == 1
        assert asyncio.run(db.meta_ad_search_dates([phrase, "never searched"], "US")) == {phrase: today}
        assert asyncio.run(db.meta_ad_search_dates([phrase], "IN")) == {phrase: today - timedelta(days=1)}
    finally:
        _admin("DELETE FROM meta_ad_snapshots WHERE phrase = $1", phrase)
        _admin("DELETE FROM meta_ad_searches WHERE phrase = $1", phrase)


def test_scraper_meta_ad_counts_are_stored_once_and_a_newest_zero_marks_a_phrase_with_no_ads():
    from datetime import date, timedelta

    phrase = f"Desk Lamp {uuid.uuid4().hex[:6]}"
    today = date.today()
    count = lambda day, country, n: {"captured_on": day, "country": country, "phrase": phrase.lower(), "ad_count": n}  # noqa: E731
    try:
        assert asyncio.run(db.insert_meta_ad_counts([count(today - timedelta(days=2), "US", 40), count(today, "US", 0),
                                                     count(today, "IN", 12)])) == 3
        assert asyncio.run(db.insert_meta_ad_counts([count(today, "US", 0)])) == 0  # a re-read adds nothing
        since = today - timedelta(days=6)
        assert asyncio.run(db.phrases_without_meta_ads([phrase, "never counted"], "US", since)) == {phrase}  # matched case-blind
        assert asyncio.run(db.phrases_without_meta_ads([phrase], "IN", since)) == set()
        assert asyncio.run(db.phrases_without_meta_ads([phrase], "US", today + timedelta(days=1))) == set()  # too old to trust
    finally:
        _admin("DELETE FROM meta_ad_counts WHERE phrase = $1", phrase.lower())


def test_amazons_related_searches_are_stored_once_per_day_phrase_and_search():
    """amazon_related_searches has no id column: the insert asked for one and failed every Amazon snapshot run (2026-11-09 to 11-20)."""
    from datetime import date

    phrase = f"band ring {uuid.uuid4().hex[:6]}"
    rows = [{"captured_on": date.today(), "phrase": phrase, "related": r, "position": i} for i, r in enumerate(("band ring for women", "silver band ring"))]
    try:
        assert asyncio.run(db.insert_amazon_related(rows)) == 2
        assert asyncio.run(db.insert_amazon_related(rows)) == 0  # a retry adds nothing
        assert _admin_val("SELECT count(*) FROM amazon_related_searches WHERE phrase = $1", phrase) == 2
    finally:
        _admin("DELETE FROM amazon_related_searches WHERE phrase = $1", phrase)


def test_approved_stores_are_found_by_domain_and_only_the_engines_columns_can_be_written():
    from datetime import datetime, timezone

    tag = uuid.uuid4().hex[:8]
    approved, pending = f"zz{tag}.com", f"zzp{tag}.com"
    _admin("INSERT INTO collector_scrape_targets (domain, source, status, crawl_cursor) VALUES ($1, 'admin', 'approved', '{\"unfinished\": true}')", approved)
    _admin("INSERT INTO collector_scrape_targets (domain, source, status) VALUES ($1, 'client', 'pending')", pending)
    try:
        targets = asyncio.run(db.store_targets())
        assert approved in targets and pending not in targets
        now = datetime.now(timezone.utc)
        asyncio.run(db.update_store_target(targets[approved]["id"], crawl_cursor=None, robots_checked_at=now))
        assert asyncio.run(db.store_targets())[approved]["robots_checked_at"] == now
        assert _admin_val("SELECT crawl_cursor IS NULL FROM collector_scrape_targets WHERE domain = $1", approved)  # SQL NULL, not JSON null
        with pytest.raises(ValueError):
            asyncio.run(db.update_store_target(targets[approved]["id"], status="approved"))  # admin-only columns are refused first
    finally:
        _admin("DELETE FROM collector_scrape_targets WHERE domain = ANY($1)", [approved, pending])


def test_marketplace_listings_are_stored_once_per_capture_and_the_newest_day_is_found():
    from datetime import date, timedelta
    from decimal import Decimal

    query = f"zz kurtis {uuid.uuid4().hex[:6]}"
    today = date.today()
    row = lambda day, pid: {"marketplace": "flipkart", "country": "IN", "captured_on": day, "page_type": "category", "query": query, "city": "",  # noqa: E731
                            "pincode": None, "rank": 1, "product_id": pid, "title": "Kurta", "brand": None, "price": Decimal("405"), "mrp": None,
                            "currency": "INR", "rating": None, "rating_count": None, "in_stock": True, "badges": [], "seller": None,
                            "url": "https://www.flipkart.com/k/p/itm1", "image_url": None, "source": "collector"}
    try:
        assert asyncio.run(db.insert_marketplace_listings([row(today - timedelta(days=7), "A"), row(today, "A"), row(today, "B")])) == 3
        assert asyncio.run(db.insert_marketplace_listings([row(today, "A")])) == 0  # the same capture again adds nothing
        assert asyncio.run(db.marketplace_snapshot_dates("flipkart", "IN", "category", [query, "never read"])) == {query: today}
    finally:
        _admin("DELETE FROM marketplace_listing_snapshots WHERE query = $1", query)


def test_the_engine_reads_the_admin_switch_and_a_missing_row_counts_as_on():
    try:
        assert asyncio.run(db.switch_is_on("amazon_snapshots")) is True  # seeded on by the migration
        _admin("UPDATE platform_switches SET enabled = false WHERE name = 'amazon_snapshots'")
        assert asyncio.run(db.switch_is_on("amazon_snapshots")) is False
        assert asyncio.run(db.switch_is_on("no_such_switch")) is True
    finally:
        _admin("UPDATE platform_switches SET enabled = true WHERE name = 'amazon_snapshots'")


def test_review_samples_are_queued_once_per_asin_and_review_id():
    asin = f"T{uuid.uuid4().hex[:9]}".upper()
    row = lambda rid: {"phrase": "dog bed", "asin": asin, "review_id": rid, "rating": 5, "title": None, "body": "Great", "reviewed_on": None}  # noqa: E731
    try:
        assert asyncio.run(db.insert_review_samples([row("R1"), row("R2")])) == 2
        assert asyncio.run(db.insert_review_samples([row("R2"), row("R3")])) == 1  # R2 is already queued
        assert asyncio.run(db.insert_review_samples([])) == 0
    finally:
        _admin("DELETE FROM amazon_review_samples WHERE asin = $1", asin)


def test_the_listing_to_read_is_the_best_seller_of_the_newest_snapshot_and_a_phrase_read_lately_or_still_waiting_is_left_out():
    from datetime import date, timedelta

    tag = uuid.uuid4().hex[:6]
    today = date.today()
    names = {k: f"{k} {tag}" for k in ("best", "stale", "read", "waiting", "reread", "tie", "nosales", "few")}

    def listing(key, day, asin, bought, reviews):
        _admin("INSERT INTO amazon_listing_snapshots (captured_on, phrase, asin, rank, reviews, bought_past_month) VALUES ($1, $2, $3, 1, $4, $5)",
               today - timedelta(days=day), names[key], f"{asin}{tag}"[:10].upper().ljust(10, "0"), reviews, bought)

    try:
        listing("best", 0, "A", 1000, 500)
        listing("best", 0, "B", 3000, 150)  # sells most among the listings with 100+ reviews
        listing("best", 0, "C", 5000, 99)  # sells more, but too few reviews to read
        listing("best", 3, "D", 9000, 900)  # an older snapshot: ignored
        listing("stale", 9, "E", 1000, 500)  # snapshot older than 8 days
        for key in ("read", "waiting", "reread"):
            listing(key, 0, "F", 1000, 500)
        listing("tie", 0, "G", 2000, 300)
        listing("tie", 0, "H", 2000, 800)  # same sales: the one with more reviews
        listing("nosales", 0, "I", None, 300)
        listing("nosales", 0, "J", None, 700)  # no sales figure at all: the one with more reviews
        listing("few", 0, "K", 5000, 40)  # nothing with 100 reviews
        sentiment = "INSERT INTO phrase_sentiment (phrase, asin, measured_on, reviews_read, positive, negative, neutral, off_topic) VALUES ($1, 'X', $2, 40, 30, 5, 5, 0)"
        _admin(sentiment, names["read"], today - timedelta(days=10))  # read 10 days ago: not again for 30
        _admin(sentiment, names["reread"], today - timedelta(days=31))  # read 31 days ago: due again
        asyncio.run(db.insert_review_samples([{"phrase": names["waiting"], "asin": "WAITING01", "review_id": "r", "rating": 4, "title": None, "body": "ok", "reviewed_on": None}]))
        order = [names[k] for k in ("tie", "best", "stale", "read", "waiting", "reread", "nosales", "few")] + ["never searched"]
        got = asyncio.run(db.amazon_review_candidates(order, today, 30, 100))
        assert [p for p, _ in got] == [names["tie"], names["best"], names["reread"], names["nosales"]]  # in the order asked
        asin_of = dict(got)
        assert asin_of[names["best"]].startswith("B") and asin_of[names["tie"]].startswith("H") and asin_of[names["nosales"]].startswith("J")
        assert asyncio.run(db.amazon_review_candidates([], today, 30, 100)) == []
    finally:
        _admin("DELETE FROM amazon_listing_snapshots WHERE phrase LIKE $1", f"% {tag}")
        _admin("DELETE FROM phrase_sentiment WHERE phrase LIKE $1", f"% {tag}")
        _admin("DELETE FROM amazon_review_samples WHERE phrase LIKE $1", f"% {tag}")


def test_supplier_facts_top_ads_and_social_accounts_are_stored_once_per_day():
    from datetime import date

    tag, today = uuid.uuid4().hex[:8], date.today()
    listing = {"marketplace": "alibaba", "country": "US", "captured_on": today, "page_type": "search", "query": tag, "city": "", "pincode": None,
               "rank": 1, "product_id": tag, "title": "Air fryer", "brand": None, "price": 88, "mrp": None, "currency": "USD", "rating": None,
               "rating_count": None, "in_stock": None, "badges": [], "seller": "Ningbo Appliance Co.", "url": "https://x.test", "image_url": None,
               "source": "scraper", "facts": {"min_order": 2}}
    ad = {"captured_on": today, "country": "US", "phrase": tag, "ad_id": "1", "page_id": "p1", "page_name": "Brand A", "started_on": today,
          "platforms": ["facebook"], "ad_variants": 6, "landing_domain": "brand-a.com"}
    account = {"captured_on": today, "account": f"tiktok:@{tag}", "platform": "tiktok", "handle": f"@{tag}", "title": "Nike", "url": "https://x.test",
               "followers": 9_490_297, "following": 1, "likes": 3_000_000_000, "post_count": 5, "verified": True, "category": None, "bio_link": None,
               "image_url": None}
    post = {"captured_on": today, "post_id": f"youtube:{tag}", "account": f"youtube:@{tag}", "title": "New shoe", "url": "https://x.test",
            "views": 5_000_000_000, "posted_on": today}
    try:
        for insert, row in ((db.insert_meta_top_ads, ad), (db.insert_social_accounts, account), (db.insert_social_posts, post)):
            assert asyncio.run(insert([row])) == 1
            assert asyncio.run(insert([row])) == 0  # a re-read of the day adds nothing
        assert asyncio.run(db.insert_marketplace_listings([listing, {**listing, "product_id": f"{tag}-2", "facts": None}])) == 2
        assert _admin_val("SELECT (facts->>'min_order')::int FROM marketplace_listing_snapshots WHERE product_id = $1", tag) == 2
        assert _admin_val("SELECT facts IS NULL FROM marketplace_listing_snapshots WHERE product_id = $1", f"{tag}-2") is True  # not a JSON null
    finally:
        _admin("DELETE FROM marketplace_listing_snapshots WHERE query = $1", tag)
        _admin("DELETE FROM meta_top_ads WHERE phrase = $1", tag)
        _admin("DELETE FROM social_account_snapshots WHERE handle = $1", f"@{tag}")
        _admin("DELETE FROM social_post_snapshots WHERE post_id = $1", f"youtube:{tag}")
