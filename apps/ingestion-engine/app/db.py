"""Deliberately thin — Core table definitions mirroring apps/api's
migration 0017 exactly, not the main app's full ORM. This service only
ever does one thing to the database: INSERT into these two tables (the
app_ingestion role, created by that same migration, can't do anything
else). Pulling in apps/api's SQLAlchemy models would mean importing a
whole other app's ORM (tenant tables, RLS-aware session helpers, none of
which apply here) just to reach two tables — a real coupling cost for no
real benefit, when this service and apps/api already agree on the schema
through the migration itself as the single source of truth.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import BigInteger, Boolean, Column, Date, Float, Integer, MetaData, Numeric, String, Table, Text, TIMESTAMP, func, literal_column, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID, insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.raw_archive import archive

metadata = MetaData()

staged_raw_signals = Table(
    "staged_raw_signals",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("source", String, nullable=False),
    Column("external_id", String, nullable=True),
    Column("raw_text", Text, nullable=False),
    Column("engagement", Integer, nullable=True),
    Column("scraped_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("processed_at", TIMESTAMP(timezone=True), nullable=True),
    # Migration 0037 — evidence/provenance, all optional per connector.
    Column("url", Text, nullable=True),
    Column("published_at", TIMESTAMP(timezone=True), nullable=True),
    Column("query", Text, nullable=True),
    Column("metrics", JSONB, nullable=True),
    Column("collector", String, nullable=True),
    Column("collector_run_id", String, nullable=True),
    Column("query_set_version", String, nullable=True),
)

# SELECT-only (migration 0037) — read for the admin kill switch below.
trend_sources = Table(
    "trend_sources",
    metadata,
    Column("name", String, nullable=False),
    Column("enabled", Boolean, nullable=False),
)

# SELECT-only (migration 0051) — the generic search phrases of the clients' products,
# published by apps/api (app/tasks/client_keywords.py). No organisation id by design.
collector_seed_keywords = Table(
    "collector_seed_keywords",
    metadata,
    Column("keyword", String, primary_key=True),
    Column("rank", Integer, nullable=False),
)
# Read-only (migration 0099) — the phrases clients track in the rank tracker beyond their own products, published by the API.
collector_rank_phrases = Table(
    "collector_rank_phrases",
    metadata,
    Column("phrase", String, primary_key=True),
    Column("rank", Integer, nullable=False),
)
# INSERT-only (migration 0099) — Amazon's related searches on each Amazon search (connectors/amazon_products.parse_related).
# Read-only (migration 0115) — the phrases of the clients that gave their website, for the Google rank tracker, published by the API
# (app/tasks/client_keywords.py). Phrase only, never an organisation or a website.
collector_google_phrases = Table(
    "collector_google_phrases",
    metadata,
    Column("phrase", String, primary_key=True),
    Column("rank", Integer, nullable=False),
)
# INSERT-only (migration 0115) — Google's organic results for a phrase on a day (connectors/google_serp.parse_serp). Market data, no RLS.
google_serp_snapshots = Table(
    "google_serp_snapshots",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("phrase", String, primary_key=True),
    Column("depth", Integer, nullable=False),
    Column("results", JSONB, nullable=False),
    Column("features", ARRAY(String), nullable=False),
)
amazon_related_searches = Table(
    "amazon_related_searches",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("phrase", String, primary_key=True),
    Column("related", String, primary_key=True),
    Column("position", Integer, nullable=False),
)

# SELECT-only (migration 0069) — the industries some active client chose, published by apps/api. No organisation id by design.
collector_industries = Table("collector_industries", metadata, Column("industry", String, primary_key=True))

# SELECT-only (migration 0076) — a search phrase for each Best Sellers chart product, written by apps/api.
market_product_phrases = Table("market_product_phrases", metadata, Column("asin", String, primary_key=True), Column("phrase", String), Column("last_seen_on", Date))

# SELECT/INSERT/UPDATE (migration 0071) — the e-commerce creators tracked weekly. Discovery adds `pending` rows; admins approve.
tracked_creators = Table(
    "tracked_creators",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("platform", String, nullable=False),
    Column("handle", String, nullable=False),
    Column("name", String, nullable=False),
    Column("followers", BigInteger),
    Column("profile_url", Text, nullable=False),
    Column("selling_signals", ARRAY(String), nullable=False),
    Column("status", String, nullable=False),
    Column("source", String, nullable=False),
    Column("updated_at", TIMESTAMP(timezone=True)),
    Column("last_tracked_on", Date),
)

# SELECT, and UPDATE on the crawl columns only (migration 0091) — the competitor stores an admin approved. The product scraper reads
# them (since 2026-11-06); this service writes back what each read learned and may mark a store blocked, never approve one.
collector_scrape_targets = Table(
    "collector_scrape_targets",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("domain", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("status", String, nullable=False),
    Column("allow_stealth", Boolean, nullable=False),
    Column("use_llm", Boolean, nullable=False),  # an admin's choice (migration 0093): read its pages by AI extraction
    Column("product_url_pattern", Text),
    Column("locale_path", String),
    Column("robots_checked_at", TIMESTAMP(timezone=True)),
    Column("robots_allows", Boolean),
    Column("last_crawled_at", TIMESTAMP(timezone=True)),
    Column("consecutive_failures", Integer, nullable=False),
    Column("last_error", Text),
    Column("blocked_at", TIMESTAMP(timezone=True)),
    Column("crawl_cursor", JSONB(none_as_null=True)),  # None must be SQL NULL: a JSON null would keep a finished store "unfinished" (due every run)
    Column("product_count", Integer),
    Column("catalogue_complete", Boolean, nullable=False),
    Column("updated_at", TIMESTAMP(timezone=True)),
)
TARGET_ENGINE_COLUMNS = {"kind", "robots_checked_at", "robots_allows", "last_crawled_at", "consecutive_failures", "last_error", "blocked_at",
                         "crawl_cursor", "product_count", "catalogue_complete"}

# INSERT-only (migration 0091) — one competitor store product per day, from the product scraper's `stores` feed (connectors/scrape_feed.py).
competitor_product_snapshots = Table(
    "competitor_product_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("domain", String, nullable=False),
    Column("product_key", String, nullable=False),
    Column("url", Text),
    Column("title", String(300)),
    Column("brand", String(120)),
    Column("product_type", String(120)),
    Column("tags", ARRAY(String), nullable=False, server_default="{}"),
    Column("price", Numeric(12, 2)),
    Column("compare_at_price", Numeric(12, 2)),
    Column("currency", String(3)),
    Column("availability", String(20)),
    Column("rating", Numeric(3, 1)),
    Column("reviews", Integer),
    Column("image_url", Text),
    Column("collector_run_id", String),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)

# INSERT-only (migration 0061) — Amazon US listings per client phrase, from app/connectors/amazon_products.py.
# Migration 0094 (apps/api): one row per product per captured marketplace listing page per day. The engine writes source='collector' rows.
marketplace_listing_snapshots = Table(
    "marketplace_listing_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("marketplace", String, nullable=False),
    Column("country", String, nullable=False),
    Column("captured_on", Date, nullable=False),
    Column("page_type", String, nullable=False),
    Column("query", String, nullable=False),
    Column("city", String, nullable=False),
    Column("pincode", String),
    Column("rank", Integer, nullable=False),
    Column("product_id", String, nullable=False),
    Column("title", String, nullable=False),
    Column("brand", String),
    Column("price", Numeric(12, 2), nullable=False),
    Column("mrp", Numeric(12, 2)),
    Column("currency", String, nullable=False),
    Column("rating", Numeric(3, 1)),
    Column("rating_count", Integer),
    Column("in_stock", Boolean),
    Column("badges", ARRAY(String), nullable=False),
    Column("seller", String),
    Column("url", Text, nullable=False),
    Column("image_url", Text),
    Column("source", String, nullable=False),
    Column("facts", JSONB(none_as_null=True)),  # migration 0121: AliExpress and Alibaba supplier facts
)
MARKETPLACE_KEY = ["marketplace", "country", "captured_on", "page_type", "query", "city", "product_id"]

# Migration 0106 (apps/api): the product page facts of the top 10 of each Amazon Best Sellers chart, one row per product per day
# (the scraper's `amazon_products` source, read by connectors/scrape_feed.py).
bestseller_product_snapshots = Table(
    "bestseller_product_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("country", String, nullable=False),
    Column("captured_on", Date, nullable=False),
    Column("asin", String, nullable=False),
    Column("chart", String, nullable=False),
    Column("title", String, nullable=False),
    Column("brand", String),
    Column("price", Numeric(12, 2)),
    Column("mrp", Numeric(12, 2)),
    Column("currency", String),
    Column("rating", Numeric(3, 1)),
    Column("rating_count", Integer),
    Column("in_stock", Boolean),
    Column("bought_past_month", Integer),
    Column("bsr", Integer),
    Column("bsr_category", String),
    Column("sub_ranks", ARRAY(String), nullable=False, server_default="{}"),
    Column("seller", String),
    Column("first_available", String),
    Column("url", Text, nullable=False),
    Column("image_url", Text),
)
BESTSELLER_PRODUCT_KEY = ["country", "captured_on", "asin"]

amazon_listing_snapshots = Table(
    "amazon_listing_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("phrase", String, nullable=False),
    Column("asin", String, nullable=False),
    Column("rank", Integer, nullable=True),
    Column("organic_rank", Integer, nullable=True),  # migration 0097: place among organic results only
    Column("title", Text, nullable=True),
    Column("price", Numeric(10, 2), nullable=True),
    Column("rating", Numeric(3, 1), nullable=True),
    Column("reviews", Integer, nullable=True),
    Column("bought_past_month", Integer, nullable=True),
    Column("best_seller", Boolean, nullable=False, server_default="false"),
    Column("amazon_choice", Boolean, nullable=False, server_default="false"),
    Column("special_offers", ARRAY(String), nullable=False, server_default="{}"),  # migration 0078
    Column("image_url", Text, nullable=True),  # migration 0079
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# INSERT-only (migration 0098) — the sponsored listings of each Amazon search, apart from the organic ones (connectors/amazon_products.parse_sponsored).
amazon_sponsored_snapshots = Table(
    "amazon_sponsored_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("phrase", String, nullable=False),
    Column("asin", String(10), nullable=False),
    Column("page_rank", Integer, nullable=False),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# SELECT, INSERT (migration 0104) — one row per Meta Ad Library search (connectors/meta_ad_library.py), so a search that found no ads reads as
# "no brands advertising", not as "never searched".
meta_ad_searches = Table(
    "meta_ad_searches",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("country", String(2), primary_key=True),
    Column("phrase", String, primary_key=True),
    Column("ads_returned", Integer, nullable=False),
    Column("reported_total", Integer, nullable=True),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# SELECT, INSERT (migration 0107) — the product scraper's free count of active Meta ads per keyword, country and day (scrape_feed.py).
meta_ad_counts = Table(
    "meta_ad_counts",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("country", String(2), primary_key=True),
    Column("phrase", String, primary_key=True),
    Column("ad_count", Integer, nullable=False),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# SELECT, INSERT (migration 0121) — the scraper's top ads per keyword and its public social accounts and their posts (scrape_feed.py).
meta_top_ads = Table(
    "meta_top_ads",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("country", String(2), primary_key=True),
    Column("phrase", String, primary_key=True),
    Column("ad_id", String(64), primary_key=True),
    Column("page_id", String(64)),
    Column("page_name", String(200), nullable=False),
    Column("started_on", Date),
    Column("platforms", ARRAY(String), nullable=False),
    Column("ad_variants", Integer),
    Column("landing_domain", String(255)),
)
social_account_snapshots = Table(
    "social_account_snapshots",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("account", String(200), primary_key=True),
    Column("platform", String(40), nullable=False),
    Column("handle", String(120), nullable=False),
    Column("title", String(300), nullable=False),
    Column("url", Text, nullable=False),
    Column("followers", BigInteger),
    Column("following", BigInteger),
    Column("likes", BigInteger),
    Column("post_count", BigInteger),
    Column("verified", Boolean),
    Column("category", String(120)),
    Column("bio_link", Text),
    Column("image_url", Text),
)
social_post_snapshots = Table(
    "social_post_snapshots",
    metadata,
    Column("captured_on", Date, primary_key=True),
    Column("post_id", String(200), primary_key=True),
    Column("account", String(200), nullable=False),
    Column("title", String(300), nullable=False),
    Column("url", Text, nullable=False),
    Column("views", BigInteger),
    Column("posted_on", Date),
)
# INSERT-only (migration 0104) — the active ads of each Meta Ad Library search: advertiser and start day, never the ad's text or media.
meta_ad_snapshots = Table(
    "meta_ad_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("country", String(2), nullable=False),
    Column("phrase", String, nullable=False),
    Column("ad_id", String(64), nullable=False),
    Column("page_id", String(64), nullable=True),
    Column("page_name", String(200), nullable=False),
    Column("started_on", Date, nullable=True),
    Column("platforms", ARRAY(String), nullable=False, server_default="{}"),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# INSERT-only (migration 0068) — Amazon US Best Sellers charts, one row per product per chart per collection, from app/connectors/amazon_bestsellers.py.
amazon_bestseller_snapshots = Table(
    "amazon_bestseller_snapshots",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("marketplace", String, nullable=False, server_default="com"),
    Column("list_key", String, nullable=False),
    Column("list_label", String, nullable=False),
    Column("industry", String, nullable=False),
    Column("rank", Integer, nullable=False),
    Column("asin", String, nullable=False),
    Column("title", Text, nullable=False),
    Column("price", Numeric(10, 2), nullable=True),
    Column("rating", Numeric(3, 1), nullable=True),
    Column("reviews", Integer, nullable=True),
    Column("image_url", Text, nullable=True),  # migration 0079
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# SELECT, INSERT (migration 0064) — recent Amazon reviews waiting for the API worker to count them, from app/connectors/amazon_reviews.py.
# The worker deletes each review once it is counted.
amazon_review_samples = Table(
    "amazon_review_samples",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("phrase", String, nullable=False),
    Column("asin", String, nullable=False),
    Column("review_id", String, nullable=False),
    Column("rating", Integer, nullable=False),
    Column("title", Text, nullable=True),
    Column("body", Text, nullable=False),
    Column("reviewed_on", Date, nullable=True),
    Column("collected_at", TIMESTAMP(timezone=True), server_default=func.now()),
)
# SELECT only (migration 0064) — written by the API worker; read here to know which phrases were read recently.
phrase_sentiment = Table(
    "phrase_sentiment",
    metadata,
    Column("phrase", String, nullable=False),
    Column("measured_on", Date, nullable=False),
)
# SELECT only (migration 0060/0061) — the admin on/off switches the API writes.
platform_switches = Table(
    "platform_switches",
    metadata,
    Column("name", String, primary_key=True),
    Column("enabled", Boolean, nullable=False, server_default="true"),
)

# INSERT-only (migration 0042) — collector runs shown in Admin -> Monitoring
# (app/job_runs.py). Mirrors apps/api's job_runs.
job_runs = Table(
    "job_runs",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("job_name", String, nullable=False),
    Column("started_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("finished_at", TIMESTAMP(timezone=True), nullable=True),
    Column("status", String, nullable=False, server_default="running"),
    Column("duration_seconds", Float, nullable=True),
    Column("error_message", Text, nullable=True),
    Column("result_json", JSONB, nullable=True),
)

_SIGNAL_COLUMNS = (
    "source", "external_id", "raw_text", "engagement",
    "url", "published_at", "query", "metrics", "collector", "collector_run_id", "query_set_version",
)
POSTGRES_MAX_PARAMS = 32_767  # values one INSERT statement may carry
SIGNAL_BATCH = 1000  # rows per INSERT: 12 values each, well under Postgres' 32,767 a statement

# INSERT-only (migration 0053) — headlines from publishers' RSS feeds (app/connectors/news_rss.py).
news_articles = Table(
    "news_articles",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("source", String, nullable=False),
    Column("title", Text, nullable=False),
    Column("url", Text, nullable=False, unique=True),
    Column("summary", Text, nullable=True),
    Column("published_at", TIMESTAMP(timezone=True), nullable=False),
    Column("fetched_at", TIMESTAMP(timezone=True), server_default=func.now()),
)

# INSERT-only (migration 0058) — weekly snapshots from app/connectors/apify_counters.py.
social_hashtag_counters = Table(
    "social_hashtag_counters",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("platform", String, nullable=False),
    Column("hashtag", String, nullable=False),
    Column("posts_total", BigInteger, nullable=True),
    Column("views_total", BigInteger, nullable=True),
    Column("related", JSONB, nullable=True),
    Column("captured_on", Date, nullable=False),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("collector_run_id", String, nullable=True),
)
tiktok_trending_hashtags = Table(
    "tiktok_trending_hashtags",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()),
    Column("captured_on", Date, nullable=False),
    Column("country", String, nullable=False),
    Column("period_days", Integer, nullable=False),
    Column("industry_id", String, nullable=False, server_default=""),
    Column("rank", Integer, nullable=True),
    Column("hashtag", String, nullable=False),
    Column("hashtag_id", String, nullable=True),
    Column("posts", BigInteger, nullable=True),
    Column("views", BigInteger, nullable=True),
    Column("momentum", Numeric(8, 2), nullable=True),
    Column("trend_stage", String, nullable=True),
    Column("volatility", Numeric(8, 2), nullable=True),
    Column("curve", JSONB, nullable=True),
    Column("captured_at", TIMESTAMP(timezone=True), server_default=func.now()),
    Column("collector_run_id", String, nullable=True),
)

# NullPool: every Celery task body runs under its own asyncio.run(), i.e. a
# brand-new event loop per task. A pooled asyncpg connection is bound to the
# loop that opened it, so reusing one in the next task raised "attached to
# a different loop" / "Event loop is closed" — seen live on run_scrape, and
# the same code path saves every paid Apify pull. With NullPool each
# session opens its own connection in the current loop and closes it at
# the end; a handful of inserts per task makes the pooling loss irrelevant.
# (apps/api solves the same problem with fresh_worker_session(); app/quota.py
# here does the same for Redis.)
_engine = create_async_engine(settings.database_url, poolclass=NullPool)
_session_factory = async_sessionmaker(_engine, expire_on_commit=False)


def session() -> AsyncSession:
    return _session_factory()


async def insert_raw_signals(rows: list[dict]) -> int:
    """rows: [{source, external_id, raw_text, engagement}, plus any of
    migration 0037's evidence keys (url, published_at, query, metrics,
    collector, collector_run_id, query_set_version)]. Idempotent —
    mirrors raw_signals' own partial unique index (migration 0017), so
    re-running a scrape/pull only ever adds genuinely new items. Returns
    the number of rows actually inserted. Written in batches of
    SIGNAL_BATCH rows in one transaction: Postgres takes at most 32,767
    values a statement, and a row is 12 (the scraper's signals file of
    2026-11-11, ~10,000 rows, failed the whole feed read on that)."""
    if not rows:
        return 0
    await _archive_by_source("staged-signals", rows)
    inserted = 0
    async with session() as db:
        for i in range(0, len(rows), SIGNAL_BATCH):
            # Every row gets every column (missing -> NULL): a multi-row
            # INSERT needs identical keys, and connectors differ in which
            # evidence fields they can supply.
            stmt = (
                pg_insert(staged_raw_signals)
                .values([{**{c: r.get(c) for c in _SIGNAL_COLUMNS}, "id": uuid.uuid4()} for r in rows[i:i + SIGNAL_BATCH]])
                .on_conflict_do_nothing(
                    index_elements=["source", "external_id"],
                    index_where=staged_raw_signals.c.external_id.is_not(None),
                )
                .returning(staged_raw_signals.c.id)
            )
            inserted += len((await db.execute(stmt)).all())
        await db.commit()
    # Rows skipped as duplicates are NOT counted — this used to return
    # len(rows), so a re-pull of the same posts reported them as new.
    return inserted


async def _insert_snapshot_rows(table: Table, rows: list[dict], conflict_columns: list[str]) -> int:
    """Idempotent bulk insert for the weekly snapshot tables: a second run on the same day (a retry)
    adds nothing. Returns the number of rows actually inserted. A table keyed by its own columns (amazon_related_searches)
    has no id: asking for one failed every Amazon snapshot run from 2026-11-09 to 11-20, after the listings were saved."""
    if not rows:
        return 0
    has_id = "id" in table.c
    # One INSERT takes at most 32,767 values: a day of amazon.in search results (~2,900 rows x 15 columns) failed every
    # India feed read from 2026-12-01 in one statement. Batches sized by the widest row stay under it, in one transaction.
    batch = POSTGRES_MAX_PARAMS // (max(len(r) for r in rows) + has_id)
    inserted = 0
    async with session() as db:
        for i in range(0, len(rows), batch):
            stmt = (
                pg_insert(table)
                .values([{**r, "id": uuid.uuid4()} if has_id else r for r in rows[i:i + batch]])
                .on_conflict_do_nothing(index_elements=conflict_columns)
                .returning(table.c.id if has_id else table.c[conflict_columns[0]])
            )
            inserted += len((await db.execute(stmt)).all())
        await db.commit()
    return inserted


async def insert_social_counters(rows: list[dict]) -> int:
    """rows: [{platform, hashtag, posts_total, views_total, related, captured_on, collector_run_id}]."""
    return await _insert_snapshot_rows(social_hashtag_counters, rows, ["platform", "hashtag", "captured_on"])


async def hashtags_counted_today(hashtags: list[str]) -> set[str]:
    """Hashtags that already have today's counter snapshot, so a second upload the same day does not pay for them again."""
    if not hashtags:
        return set()
    async with session() as db:
        rows = await db.execute(
            select(social_hashtag_counters.c.hashtag)
            .where(social_hashtag_counters.c.hashtag.in_(hashtags), social_hashtag_counters.c.captured_on == datetime.now(timezone.utc).date())
            .distinct()
        )
        return {r[0] for r in rows}


async def latest_counter_dates(hashtags: list[str]) -> dict[str, date]:
    """{hashtag: the day its stalest platform was last counted}, for the hashtags that have a count. A platform that has never counted
    the tag is left out (some tags only exist on one platform), but one that counted it before and came back empty on the last run
    keeps the tag due, so the next daily run tries again instead of waiting a week (Instagram came back empty for every tag at 04:00
    UTC from 9 to 14 October 2026, while TikTok's counts on the same runs made the tags look fresh)."""
    if not hashtags:
        return {}
    async with session() as db:
        rows = await db.execute(
            select(social_hashtag_counters.c.hashtag, func.max(social_hashtag_counters.c.captured_on))
            .where(social_hashtag_counters.c.hashtag.in_(hashtags))
            .group_by(social_hashtag_counters.c.hashtag, social_hashtag_counters.c.platform)
        )
        out: dict[str, date] = {}
        for tag, newest in rows:
            out[tag] = min(out.get(tag, newest), newest)
        return out


async def hashtag_sizes(hashtags: list[str]) -> dict[str, int]:
    """{hashtag: its post count on the platform where it is biggest, from the newest count}, for the hashtags counted before. A tag
    is chosen by this size, not by a cutoff: growth can only be measured on a count big enough to show it."""
    if not hashtags:
        return {}
    async with session() as db:
        rows = await db.execute(
            select(social_hashtag_counters.c.platform, social_hashtag_counters.c.hashtag, social_hashtag_counters.c.posts_total)
            .where(social_hashtag_counters.c.hashtag.in_(hashtags), social_hashtag_counters.c.posts_total.is_not(None))
            .order_by(social_hashtag_counters.c.platform, social_hashtag_counters.c.hashtag, social_hashtag_counters.c.captured_on.desc())
            .distinct(social_hashtag_counters.c.platform, social_hashtag_counters.c.hashtag)
        )
        sizes: dict[str, int] = {}
        for _platform, tag, posts in rows:
            sizes[tag] = max(sizes.get(tag, 0), int(posts))
        return sizes


async def keywords_sampled_recently(keywords: list[str], days: int = 3) -> set[str]:
    """Phrases whose TikTok or YouTube videos were already pulled in the last `days` days (the paid part of a social pull)."""
    if not keywords:
        return set()
    async with session() as db:
        rows = await db.execute(
            select(staged_raw_signals.c.query)
            .where(
                staged_raw_signals.c.source.in_(("apify_tiktok", "apify_youtube")),
                staged_raw_signals.c.query.in_(keywords),
                staged_raw_signals.c.scraped_at >= datetime.now(timezone.utc) - timedelta(days=days),
            )
            .distinct()
        )
        return {r[0] for r in rows}


async def insert_amazon_snapshots(rows: list[dict]) -> int:
    """rows from connectors/amazon_products.parse_listings. Idempotent per (day, phrase, ASIN)."""
    return await _insert_snapshot_rows(amazon_listing_snapshots, rows, ["captured_on", "phrase", "asin"])


async def rank_phrases() -> list[str]:
    """The phrases clients track in the rank tracker beyond their own products, oldest tracking first (lowest rank)."""
    async with session() as db:
        return list((await db.execute(select(collector_rank_phrases.c.phrase).order_by(collector_rank_phrases.c.rank))).scalars().all())


async def google_phrases() -> list[str]:
    """The phrases of the clients that gave their website, in the API's order (round-robin across clients)."""
    async with session() as db:
        return list((await db.execute(select(collector_google_phrases.c.phrase).order_by(collector_google_phrases.c.rank))).scalars().all())


async def google_serp_dates(phrases: list[str]) -> dict[str, date]:
    """{phrase: date of its newest Google read} for the phrases that have one."""
    if not phrases:
        return {}
    async with session() as db:
        rows = await db.execute(select(google_serp_snapshots.c.phrase, func.max(google_serp_snapshots.c.captured_on))
                                .where(google_serp_snapshots.c.phrase.in_(phrases)).group_by(google_serp_snapshots.c.phrase))
        return {phrase: day for phrase, day in rows}


async def insert_google_serps(rows: list[dict]) -> int:
    """rows from connectors/google_serp.parse_serp. Idempotent per (day, phrase)."""
    return await _insert_snapshot_rows(google_serp_snapshots, rows, ["captured_on", "phrase"])


async def insert_amazon_related(rows: list[dict]) -> int:
    """rows from connectors/amazon_products.parse_related. Idempotent per (day, phrase, related search)."""
    return await _insert_snapshot_rows(amazon_related_searches, rows, ["captured_on", "phrase", "related"])


async def insert_amazon_sponsored(rows: list[dict]) -> int:
    """rows from connectors/amazon_products.parse_sponsored. Idempotent per (day, phrase, ASIN)."""
    return await _insert_snapshot_rows(amazon_sponsored_snapshots, rows, ["captured_on", "phrase", "asin"])


async def insert_meta_ad_searches(rows: list[dict]) -> int:
    return await _insert_snapshot_rows(meta_ad_searches, rows, ["captured_on", "country", "phrase"])


async def insert_meta_ads(rows: list[dict]) -> int:
    return await _insert_snapshot_rows(meta_ad_snapshots, rows, ["captured_on", "country", "phrase", "ad_id"])


async def insert_meta_ad_counts(rows: list[dict]) -> int:
    """rows from connectors/scrape_feed.meta_ad_count_row. Idempotent per (day, country, phrase)."""
    return await _insert_snapshot_rows(meta_ad_counts, rows, ["captured_on", "country", "phrase"])


async def insert_meta_top_ads(rows: list[dict]) -> int:
    """rows from connectors/scrape_feed.meta_top_ad_row. Idempotent per (day, country, phrase, ad)."""
    return await _insert_snapshot_rows(meta_top_ads, rows, ["captured_on", "country", "phrase", "ad_id"])


async def insert_social_accounts(rows: list[dict]) -> int:
    """rows from connectors/scrape_feed.social_account_row. Idempotent per (day, account)."""
    return await _insert_snapshot_rows(social_account_snapshots, rows, ["captured_on", "account"])


async def insert_social_posts(rows: list[dict]) -> int:
    """rows from connectors/scrape_feed.social_post_row. Idempotent per (day, post)."""
    return await _insert_snapshot_rows(social_post_snapshots, rows, ["captured_on", "post_id"])


async def phrases_without_meta_ads(phrases: list[str], country: str, since: date) -> set[str]:
    """The phrases whose newest scraper count in `country` since `since` is 0 active ads: no brands to list, so no paid search."""
    if not phrases:
        return set()
    t = meta_ad_counts.c
    async with session() as db:
        rows = await db.execute(
            select(t.phrase, t.ad_count).distinct(t.phrase)
            .where(t.phrase.in_([p.lower() for p in phrases]), t.country == country, t.captured_on >= since)
            .order_by(t.phrase, t.captured_on.desc())
        )
        zero = {phrase for phrase, count in rows if count == 0}
    return {p for p in phrases if p.lower() in zero}


async def meta_ad_search_dates(phrases: list[str], country: str) -> dict[str, date]:
    """{phrase: date of its newest Meta Ad Library search in `country`} for the phrases searched there."""
    if not phrases:
        return {}
    async with session() as db:
        rows = await db.execute(
            select(meta_ad_searches.c.phrase, func.max(meta_ad_searches.c.captured_on))
            .where(meta_ad_searches.c.phrase.in_(phrases), meta_ad_searches.c.country == country)
            .group_by(meta_ad_searches.c.phrase)
        )
        return {phrase: day for phrase, day in rows}


async def insert_marketplace_listings(rows: list[dict]) -> int:
    """rows from connectors/flipkart.parse_listing. Idempotent per capture key (MARKETPLACE_KEY): a second run the same day adds nothing."""
    return sum([await _insert_snapshot_rows(marketplace_listing_snapshots, rows[i:i + 1000], MARKETPLACE_KEY) for i in range(0, len(rows), 1000)])


async def insert_bestseller_products(rows: list[dict]) -> int:
    """rows from connectors/scrape_feed.bestseller_product_row. Idempotent per (country, day, ASIN): a re-read of the day adds nothing."""
    return sum([await _insert_snapshot_rows(bestseller_product_snapshots, rows[i:i + 1000], BESTSELLER_PRODUCT_KEY)
                for i in range(0, len(rows), 1000)])


async def marketplace_snapshot_dates(marketplace: str, country: str, page_type: str, queries: list[str]) -> dict[str, date]:
    """{query: date of its newest snapshot} on one marketplace, for the queries that have one."""
    if not queries:
        return {}
    t = marketplace_listing_snapshots.c
    async with session() as db:
        rows = await db.execute(
            select(t.query, func.max(t.captured_on))
            .where(t.marketplace == marketplace, t.country == country, t.page_type == page_type, t.query.in_(queries))
            .group_by(t.query)
        )
        return {query: day for query, day in rows}


async def amazon_snapshot_dates(phrases: list[str]) -> dict[str, date]:
    """{phrase: date of its newest snapshot} for the phrases that have one."""
    if not phrases:
        return {}
    async with session() as db:
        rows = await db.execute(
            select(amazon_listing_snapshots.c.phrase, func.max(amazon_listing_snapshots.c.captured_on))
            .where(amazon_listing_snapshots.c.phrase.in_(phrases))
            .group_by(amazon_listing_snapshots.c.phrase)
        )
        return {phrase: day for phrase, day in rows}


async def insert_bestseller_snapshots(rows: list[dict]) -> int:
    """rows from connectors/amazon_bestsellers.parse_chart. Idempotent per (day, marketplace, chart, ASIN)."""
    return await _insert_snapshot_rows(amazon_bestseller_snapshots, rows, ["captured_on", "marketplace", "list_key", "asin"])


async def bestseller_snapshot_dates(list_keys: list[str]) -> dict[str, date]:
    """{chart key: date of its newest snapshot} for the charts that have one."""
    if not list_keys:
        return {}
    async with session() as db:
        rows = await db.execute(
            select(amazon_bestseller_snapshots.c.list_key, func.max(amazon_bestseller_snapshots.c.captured_on))
            .where(amazon_bestseller_snapshots.c.list_key.in_(list_keys))
            .group_by(amazon_bestseller_snapshots.c.list_key)
        )
        return {key: day for key, day in rows}


async def insert_review_samples(rows: list[dict]) -> int:
    """rows from connectors/amazon_reviews.parse_reviews. A review already queued (same ASIN and review id) is not queued twice."""
    return await _insert_snapshot_rows(amazon_review_samples, rows, ["asin", "review_id"])


async def amazon_review_candidates(phrases: list[str], today: date, refresh_days: int, min_reviews: int) -> list[tuple[str, str]]:
    """[(phrase, ASIN)] in the order of `phrases`: the listing that sells most in the phrase's newest Amazon snapshot (Amazon's own rounded
    sales figure, then review count), when that snapshot is under 8 days old and the listing has at least `min_reviews` reviews. Phrases
    whose buyers were read in the last `refresh_days` days, or whose reviews are still waiting to be counted, are left out."""
    if not phrases:
        return []
    snap, samples, read = amazon_listing_snapshots, amazon_review_samples, phrase_sentiment
    async with session() as db:
        listings = (await db.execute(
            select(snap.c.phrase, snap.c.captured_on, snap.c.asin, snap.c.reviews, snap.c.bought_past_month)
            .where(snap.c.phrase.in_(phrases), snap.c.captured_on >= today - timedelta(days=8))
        )).all()
        done = {r[0] for r in await db.execute(select(read.c.phrase).where(read.c.phrase.in_(phrases), read.c.measured_on >= today - timedelta(days=refresh_days)))}
        waiting = {r[0] for r in await db.execute(select(samples.c.phrase).where(samples.c.phrase.in_(phrases)).distinct())}
    newest: dict[str, date] = {}
    for phrase, day, *_ in listings:
        newest[phrase] = max(day, newest.get(phrase, day))
    best: dict[str, tuple[int, int, str]] = {}
    for phrase, day, asin, reviews, bought in listings:
        if day == newest[phrase] and (reviews or 0) >= min_reviews:
            best[phrase] = max(best.get(phrase, (-1, -1, "")), (bought or 0, reviews or 0, asin))
    return [(p, best[p][2]) for p in phrases if p in best and p not in done and p not in waiting]


async def switch_is_on(name: str) -> bool:
    """An admin switch (apps/api app/switches.py). No row means on. A read that fails raises: a collector that cannot check does not collect."""
    async with session() as db:
        enabled = await db.scalar(select(platform_switches.c.enabled).where(platform_switches.c.name == name))
    return True if enabled is None else enabled


async def keyword_volume_signals_known(keywords: list[str]) -> set[str]:
    """Phrases that already have their keyword-volume signal. Its id is `keyword-<phrase>` with no date, so there is one per
    phrase for good and a second paid call for it inserts nothing (run 5, 2026-10-07: $0.09 for 0 signals)."""
    if not keywords:
        return set()
    async with session() as db:
        rows = await db.execute(
            select(staged_raw_signals.c.external_id).where(
                staged_raw_signals.c.source == "dataforseo_keywords",
                staged_raw_signals.c.external_id.in_([f"keyword-{k}" for k in keywords]),
            )
        )
        return {r[0].removeprefix("keyword-") for r in rows}


async def insert_trending_hashtags(rows: list[dict]) -> int:
    """rows: one per hashtag per industry slice, with captured_on and the trend fields."""
    return await _insert_snapshot_rows(
        tiktok_trending_hashtags, rows, ["captured_on", "country", "period_days", "industry_id", "hashtag"]
    )


async def insert_news_articles(rows: list[dict]) -> int:
    """rows: [{source, title, url, summary, published_at}]. Idempotent on url, so a
    re-read feed only adds articles not seen before. Returns the number inserted."""
    if not rows:
        return 0
    await archive("staged-news", "news_rss", rows)
    async with session() as db:
        stmt = (
            pg_insert(news_articles)
            .values([{**r, "id": uuid.uuid4()} for r in rows])
            .on_conflict_do_nothing(index_elements=["url"])
            .returning(news_articles.c.id)
        )
        inserted = len((await db.execute(stmt)).all())
        await db.commit()
    return inserted


async def _archive_by_source(kind: str, rows: list[dict]) -> None:
    """S3 copy of every staged row, before the insert — the full record
    once RDS drops old signals (app/raw_archive.py)."""
    by_source: dict[str, list[dict]] = {}
    for r in rows:
        by_source.setdefault(r["source"], []).append(r)
    for source, source_rows in by_source.items():
        await archive(kind, source, source_rows)


async def enabled_in_admin(source_names) -> set[str]:
    """The subset of `source_names` an admin has NOT disabled in Admin ->
    Sources. Before this the toggle only paused consumption on the API
    side — this service kept collecting (and Apify kept billing) for a
    disabled source. A source with no trend_sources row counts as enabled
    (same fail-open as apps/api's is_source_enabled); a database error
    propagates, so a task that can't check doesn't collect.
    """
    names = set(source_names)
    if not settings.respect_admin_source_toggle or not names:
        return names
    async with session() as db:
        rows = (await db.execute(select(trend_sources.c.name, trend_sources.c.enabled).where(trend_sources.c.name.in_(names)))).all()
    disabled = {name for name, enabled in rows if not enabled}
    return names - disabled


async def is_enabled_in_admin(source_name: str) -> bool:
    return source_name in await enabled_in_admin([source_name])


async def save_creator_candidates(candidates: list[dict]) -> int:
    """Discovery's candidates into tracked_creators as `pending`: {platform, handle, name, followers, profile_url, selling_signals}.
    A known account keeps its status (an admin's approval or rejection stands); its name, audience and signals are refreshed.
    Returns the number of new rows."""
    if not candidates:
        return 0
    new = 0
    async with session() as db:
        for c in candidates:
            stmt = pg_insert(tracked_creators).values(
                id=uuid.uuid4(), platform=c["platform"], handle=c["handle"].lower().lstrip("@"), name=c["name"], followers=c.get("followers"),
                profile_url=c["profile_url"], selling_signals=sorted(c.get("selling_signals") or []), status="pending", source="discovery",
            )
            result = await db.execute(stmt.on_conflict_do_update(
                constraint="uq_tracked_creators_platform_handle",
                set_={"name": stmt.excluded.name, "followers": stmt.excluded.followers, "selling_signals": stmt.excluded.selling_signals,
                      "updated_at": func.now()},
            ).returning(literal_column("(xmax = 0)")))  # true when the row was inserted, false when an existing one was updated
            new += bool(result.scalar())
        await db.commit()
        return new


async def store_targets() -> dict[str, dict]:
    """The approved stores by domain, with what the scraper's feed is checked against before it is written back."""
    t = collector_scrape_targets
    async with session() as db:
        rows = await db.execute(select(t.c.id, t.c.domain, t.c.kind, t.c.catalogue_complete, t.c.blocked_at, t.c.robots_checked_at)
                                .where(t.c.status == "approved"))
        return {r.domain: dict(r._mapping) for r in rows}


async def update_store_target(target_id, **values) -> None:
    """Write what a store read learned (from the scraper's feed). Only the engine's own columns (migration 0091 grants no others)."""
    unknown = set(values) - TARGET_ENGINE_COLUMNS
    if unknown:
        raise ValueError(f"not an engine column: {sorted(unknown)}")
    async with session() as db:
        await db.execute(collector_scrape_targets.update().where(collector_scrape_targets.c.id == target_id)
                         .values(**values, updated_at=datetime.now(timezone.utc)))
        await db.commit()


async def known_store_products(domain: str) -> set[str]:
    """The product keys of `domain` seen on any earlier read: a key not in it is a product new at that store."""
    c = competitor_product_snapshots.c
    async with session() as db:
        return set((await db.execute(select(c.product_key).where(c.domain == domain).distinct())).scalars().all())


async def insert_store_snapshots(rows: list[dict]) -> int:
    """rows from connectors/scrape_feed (stores). Idempotent per (day, domain, product key): a second read the same day adds nothing."""
    # A big Shopify store has thousands of products: chunks keep each INSERT under Postgres's 32,767-parameter limit.
    return sum([await _insert_snapshot_rows(competitor_product_snapshots, rows[i:i + 1000], ["captured_on", "domain", "product_key"])
                for i in range(0, len(rows), 1000)])


async def due_creators(platform: str, refresh_days: int, limit: int, today: date) -> list[dict]:
    """Approved creators of a platform not tracked in the last `refresh_days` days, longest waiting first."""
    async with session() as db:
        rows = await db.execute(
            select(tracked_creators.c.id, tracked_creators.c.handle, tracked_creators.c.profile_url)
            .where(tracked_creators.c.platform == platform, tracked_creators.c.status == "approved",
                   (tracked_creators.c.last_tracked_on.is_(None)) | (tracked_creators.c.last_tracked_on <= today - timedelta(days=refresh_days)))
            .order_by(tracked_creators.c.last_tracked_on.asc().nulls_first(), tracked_creators.c.handle)
            .limit(limit)
        )
        return [dict(r._mapping) for r in rows]


async def mark_creators_tracked(ids: list, today: date, followers: dict | None = None) -> None:
    """Record that these creators were read today, and the audience their posts reported (when they did)."""
    if not ids:
        return
    followers = followers or {}
    async with session() as db:
        for creator_id in ids:
            values = {"last_tracked_on": today}
            if followers.get(creator_id):
                values["followers"] = followers[creator_id]
            await db.execute(tracked_creators.update().where(tracked_creators.c.id == creator_id).values(**values))
        await db.commit()


async def market_phrases() -> list[str]:
    """The Best Sellers chart products' phrases (migration 0076), the most recently charted first, once each."""
    async with session() as db:
        rows = (await db.execute(select(market_product_phrases.c.phrase).order_by(market_product_phrases.c.last_seen_on.desc()))).scalars().all()
    return list(dict.fromkeys(rows))


async def chosen_industries() -> set[str]:
    """The industries some active client chose (migration 0069)."""
    async with session() as db:
        return set((await db.execute(select(collector_industries.c.industry))).scalars().all())


async def client_seed_keywords() -> list[str]:
    """The clients' product search phrases, own products first (lowest rank)."""
    async with session() as db:
        rows = (await db.execute(select(collector_seed_keywords.c.keyword).order_by(collector_seed_keywords.c.rank))).scalars().all()
    return list(rows)

