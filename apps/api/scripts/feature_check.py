"""Which features have real, recent data behind them on this server. Read-only and free: it reads the database and calls nothing.

    docker compose exec api python -m scripts.feature_check        (the US server; `api-in` for India)

WORKING  its newest result is inside the age it should be refreshed in
STALE    it has worked, but nothing new arrived in that time
NEVER    nothing has ever been stored
UNUSED   the feature runs on what a client does (an upload, an order, a question), and none has done it on this server yet

WORKING means the data arrives, not that a person has checked what the screen says. Exit code 1 when a feature is STALE or NEVER.
"""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import settings

BOTH = ("US", "IN")


@dataclass(frozen=True)
class Check:
    feature: str
    table: str
    day: str  # the column holding when a row was read or made
    max_age_days: int
    where: str = "true"
    markets: tuple[str, ...] = BOTH
    by_client: bool = False  # only exists once a client does something


def _signal(feature: str, source: str, days: int, markets=BOTH) -> Check:
    return Check(feature, "raw_signals", "ingested_at", days, f"source = '{source}'", markets)


def _site(site: str, markets, days: int = 4, page: str = "search") -> Check:
    label = {"search": "Shop search", "bestseller": "Best sellers", "new_arrivals": "New releases"}[page]
    return Check(f"{label}: {site}", "marketplace_listing_snapshots", "captured_on", days, f"marketplace = '{site}' AND page_type = '{page}'", markets)


CHECKS = [
    _signal("Google Trends", "google_trends", 2),
    _signal("Instagram posts", "apify_instagram", 3),
    _signal("TikTok posts", "apify_tiktok", 3, ("US",)),
    _signal("YouTube posts", "apify_youtube", 3),
    _signal("Reddit posts", "apify_reddit", 7, ("US",)),
    _signal("X posts", "apify_x", 7),
    _signal("Threads posts", "apify_threads", 7, ("US",)),
    _signal("Pinterest posts", "apify_pinterest", 7),
    _signal("Pinterest trends", "scrape_pinterest_trends", 3),
    _signal("YouTube videos per keyword", "scrape_youtube_search", 3),
    _signal("Search volume signals (DataForSEO)", "dataforseo_keywords", 35),
    Check("News", "news_articles", "fetched_at", 2),
    Check("Creators", "tracked_creators", "updated_at", 30),
    Check("Hashtag counts", "social_hashtag_counters", "captured_at", 3),
    Check("Trending TikTok hashtags", "tiktok_trending_hashtags", "captured_on", 8, markets=("US",)),
    Check("Trend detection", "trends", "created_at", 2),
    Check("Trend relevance per client", "trend_relevance_scores", "computed_at", 2),
    Check("Opportunities above IGNORE", "opportunities", "created_at", 7, "action <> 'IGNORE'"),
    Check("Upside picks", "upside_picks", "created_at", 8),
    Check("Market readings", "phrase_market_readings", "captured_on", 3),
    Check("Keyword research", "keyword_dynamics", "captured_on", 8),
    Check("Buyer reviews read", "phrase_sentiment", "measured_on", 30),
    Check("Amazon fast sellers", "amazon_listing_snapshots", "captured_on", 8),
    Check("Google Shopping prices", "merchant_search_prices", "captured_at", 8),
    Check("Competitor stores", "competitor_product_snapshots", "captured_on", 3),
    Check("Competitor stock", "competitor_stock_checks", "captured_at", 3),
    Check("Best-seller product pages", "bestseller_product_snapshots", "captured_on", 3),
    _site("amazon", BOTH, page="bestseller"), _site("amazon", BOTH, page="new_arrivals"),
    _site("bestbuy", ("US",), page="bestseller"), _site("target", ("US",), page="bestseller"),
    *(_site(s, ("IN",), page="bestseller") for s in ("flipkart", "myntra", "snapdeal")),
    *(_site(s, ("US",)) for s in ("bestbuy", "ebay", "etsy", "walmart", "wayfair", "target")),
    *(_site(s, ("IN",)) for s in ("amazon", "ajio", "croma", "flipkart", "myntra", "nykaa", "snapdeal", "tatacliq")),
    _site("alibaba", BOTH, 9), _site("aliexpress", ("US",), 9),
    Check("Supplier facts", "marketplace_listing_snapshots", "captured_on", 9, "facts IS NOT NULL"),
    Check("Meta ads: brands (paid search)", "meta_ad_searches", "captured_on", 8, "ads_returned > 0"),
    Check("Meta ads: count per phrase", "meta_ad_counts", "captured_on", 3),
    Check("Meta ads: top ads (free scraper)", "meta_top_ads", "captured_on", 3),
    Check("Social accounts", "social_account_snapshots", "captured_on", 3),
    Check("Buy list", "purchase_recommendation_snapshots", "created_at", 8),
    Check("Demand signals", "demand_signal_snapshots", "created_at", 8),
    Check("Price alerts", "price_events", "created_at", 14),
    Check("Sales upload", "sales_history", "created_at", 45, by_client=True),
    Check("Demand forecast", "product_forecasts", "created_at", 45, by_client=True),
    Check("Purchase orders", "purchase_orders", "created_at", 45, by_client=True),
    Check("Rank tracker", "rank_events", "created_at", 45, by_client=True),
    Check("Ask", "ask_logs", "created_at", 45, by_client=True),
    Check("Weekly digest subscriptions", "digest_destinations", "created_at", 3650, by_client=True),
    Check("Shopify", "shopify_connections", "created_at", 3650, by_client=True),
]


def verdict(newest: date | None, today: date, check: Check) -> str:
    if newest is None:
        return "UNUSED" if check.by_client else "NEVER"
    if (today - newest).days <= check.max_age_days:
        return "WORKING"
    return "UNUSED" if check.by_client else "STALE"


def newest_sql(check: Check) -> str:
    return f'SELECT max("{check.day}")::date FROM "{check.table}" WHERE {check.where}'


async def run(market: str, today: date) -> list[tuple[Check, date | None, str]]:
    engine = create_async_engine(settings.database_url_platform_admin)  # SELECT-only, sees every client's rows
    out = []
    try:
        for check in (c for c in CHECKS if market in c.markets):
            async with engine.connect() as conn:
                newest = (await conn.execute(text(newest_sql(check)))).scalar()
            out.append((check, newest, verdict(newest, today, check)))
    finally:
        await engine.dispose()
    return out


def main() -> int:
    results = asyncio.run(run(settings.market, datetime.now(timezone.utc).date()))
    print(f"{settings.market}: {sum(v == 'WORKING' for *_, v in results)} of {len(results)} features have fresh data")
    for check, newest, result in sorted(results, key=lambda r: r[2]):
        print(f"{result:8} {check.feature:38} newest {newest or 'none'} (expected every {check.max_age_days} days)")
    return int(any(v in ("STALE", "NEVER") for *_, v in results))


if __name__ == "__main__":
    sys.exit(main())
