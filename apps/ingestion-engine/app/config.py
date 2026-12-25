import json
from dataclasses import dataclass

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # A distinct role (migration 0017, apps/api), and — deliberately —
    # a distinct Redis *database index* (not just a different queue name)
    # from apps/api's REDIS_URL, so this service's Celery app can never
    # accidentally pick up or collide with the main app's tasks even
    # though both point at the same Redis container.
    database_url: str = "postgresql+asyncpg://app_ingestion:app_ingestion_local_pw@localhost:5432/trend_intel"
    redis_url: str = "redis://localhost:6379/1"

    # Google Trends (app/connectors/google_trends.py) — free, unofficial
    # (pytrends), defaults off.
    google_trends_connector_enabled: bool = False
    # Clients' product keywords searched per run, ahead of the fixed list. Each costs one
    # 15-second-spaced call and Google refuses fast callers, so only a few at a time.
    google_trends_client_keywords_per_run: int = 8
    # The free pytrends route is refused by Google for most calls from a cloud address
    # (measured 2026-10-04: 4 of 14), so the clients' own keywords go to DataForSEO's
    # Google Trends data first (~$0.011 a keyword), at most this many a day (~$0.09),
    # and fall back to pytrends. Needs the DataForSEO login below.
    google_trends_dataforseo_keywords_per_day: int = 8

    # DataForSEO Keywords (app/connectors/dataforseo_keywords.py) — a paid
    # reseller of Google Ads API search-volume data (their own docs:
    # "We use Google Ads API as a data source" — a real licensed
    # relationship on their end, not a scrape). Added 2026-09-14
    # specifically as a parallel/stopgap route to the same *kind* of data
    # as keyword_planner.py while our own Google Ads API access is stuck
    # at Test level. HTTP Basic Auth with a login/password pair from
    # https://app.dataforseo.com/api-access — distinct from your
    # DataForSEO account login. Real (small) dollar cost per call, not a
    # free quota — dataforseo_daily_keyword_budget caps keyword count/day
    # as a spend governor, not a free-tier ceiling like every other
    # connector's budget here.
    dataforseo_connector_enabled: bool = False
    dataforseo_login: str = ""
    dataforseo_password: str = ""
    dataforseo_daily_keyword_budget: int = 500

    # Apify social (app/connectors/apify_social.py) — Tier 2, vendor-
    # mediated scraping of Reddit/Instagram/TikTok/X/YouTube/
    # Pinterest/Threads. The SAME risk category this codebase
    # removed amazon.py/tiktok.py over on 2026-09-09 — read that module's
    # docstring and docs/DATA_ACQUISITION_TIERS.md before enabling.
    # Pay-per-result, not a free quota: at the defaults below (50 items x
    # 7 platforms, once/day) worst case is roughly $25/month —
    # beyond Apify's $5/month free credit.
    apify_connector_enabled: bool = False
    apify_api_token: str = ""  # from https://console.apify.com/settings/integrations
    apify_platforms: str = "reddit,instagram,tiktok,x,youtube,pinterest,threads"
    # Per platform per run. X's Actor enforces a 50-tweet minimum, so it
    # uses max(this, 50) regardless.
    apify_max_items_per_platform: int = 50
    # Shared across every platform — bounds items *requested* per day,
    # not actual spend (Apify's sync endpoint returns no billing data).
    apify_daily_item_budget: int = 1500  # items REQUESTED per day (not spend; apify_monthly_budget_usd is the spend stop). A 15-product upload asks for about 240
    # Search only what the clients sell (not the fixed category keyword lists), and skip Reddit, whose search is by
    # fixed subreddit and so never reaches a client's product.
    apify_client_keywords_only: bool = True
    # Actor runs in flight at once. The Starter account allows 32 jobs and 64 GB; the TikTok video Actor runs at 4 GB each, so 10 is
    # at most 40 GB. (4 made a 15-phrase upload take over 15 minutes, 2026-10-07; a free plan caps concurrent runs at 5.)
    apify_max_concurrent_runs: int = 10
    # Items the platform says were published longer ago than this are
    # dropped (already paid for, but kept out of trend detection): live,
    # "top" searches returned a 2022 YouTube video and a 2024 tweet. 0 = keep all.
    apify_max_item_age_days: int = 30
    # Ask the Actors for recent videos only, so the pull does not pay for old ones and then drop them (live, 2026-10-07: unfiltered
    # TikTok returned 2 videos under 14 days old out of 15, ages up to 674 days; with these, 15 of 15 from the last week, at about
    # $0.005 a video). TikTok: PAST_24_HOURS / PAST_WEEK / PAST_MONTH, sorting LATEST / MOST_LIKED; YouTube: hour / today / week /
    # month, sorting relevance / date / views. Empty = unfiltered. TikTok's filters need searchSection "/video" (set automatically).
    apify_tiktok_date_filter: str = "PAST_WEEK"
    apify_tiktok_sorting: str = "MOST_LIKED"
    apify_youtube_date_filter: str = "week"
    apify_youtube_sorting: str = "views"
    # Hard dollar ceiling per Actor run, enforced by Apify (maxTotalChargeUsd).
    # Live, 10 Reddit items cost $0.068, so $0.50 covers ~50 items on the
    # priciest Actor while still stopping a runaway run.
    apify_max_charge_usd_per_run: float = 0.50

    # Weekly hashtag counters (app/connectors/apify_counters.py): total posts (Instagram) and total
    # posts and views (TikTok) per hashtag, plus TikTok's trending hashtags. About $0.009 a hashtag a
    # week, and the history a take-off model learns from (docs/APIFY_PROBE_2026-10.md). Off by default
    # because it spends Apify credit; the same Tier 2 vendor-scraping category as the social pull above.
    social_counters_enabled: bool = False
    social_counters_max_hashtags: int = 160  # clients' keywords, then chart products' phrases (owner 2026-10-14), then fixed sets
    # Instagram hashtag counts (app/connectors/apify_counters.py). The kill switch for Instagram alone: its first Actor stopped
    # counting on 2026-12-07 and was replaced on 2026-12-08; TikTok is unaffected by this switch.
    social_counters_instagram: bool = True
    social_counters_trending: bool = True  # one extra run, about $0.09, taken on Tuesdays only
    # The counters job runs every day but counts only hashtags whose last count is at least this old (or that were never counted): a
    # hashtag added on a Wednesday gets its second count 6 days later, not up to 13, and growth (which needs two counts at least 5 days
    # apart) shows a week sooner. About the same spend: each hashtag is still counted about once a week.
    social_counters_refresh_days: int = 6
    # The counters job refuses to start once the Apify account has used this much this billing month
    # (the account's own usage limit in the Apify console is a second, separate stop).
    apify_monthly_budget_usd: float = 18.0

    # Amazon snapshots (app/connectors/amazon_products.py): what Amazon US shows for each client phrase, with Amazon's own rounded
    # "bought in the past month", through DataForSEO at $0.003 a phrase (docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md). Runs daily and takes
    # only the phrases whose last snapshot is `amazon_refresh_days` old, so each is read about once a week: 40 phrases is about $0.12 a
    # week. Off by default because it spends money; Admin -> Sources has a switch (platform_switches) that stops it at once.
    amazon_snapshots_enabled: bool = False
    amazon_refresh_days: int = 6
    amazon_max_phrases_per_run: int = 60  # at most about $0.18 a run
    amazon_depth: int = 50  # listings asked for per search (about 54 come back)
    amazon_daily_search_budget: int = 100  # searches a day across all runs (a second stop, in Redis)
    # Rank tracker phase 3: the phrases clients track beyond their own products (collector_rank_phrases), read only while the Admin switch
    # `rank_tracker_new_phrases` (seeded OFF) is on, about $0.003 a phrase a read. AMAZON_RANK_REFRESH_DAYS=1 reads them daily.
    amazon_rank_refresh_days: int = 6
    amazon_rank_max_phrases_per_run: int = 100  # at most about $0.30 a run
    amazon_rank_daily_budget: int = 200  # searches a day for these phrases (in Redis, apart from the client phrases' budget)
    amazon_poll_seconds: int = 240  # how long to wait for the queued searches

    # Google rank tracker (app/connectors/google_serp.py, docs/SEO_RANK_PLAN.md part B): Google's organic results for the phrases of the
    # clients that gave their website (collector_google_phrases), read only while the Admin switch `google_rank_tracker` (seeded OFF by
    # migration 0115) is on. DataForSEO SERP API, standard queue: $0.0006 per 10 results (pricing page read 2026-12-09), so depth 30
    # (Google pages 1-3) is about $0.0018 a phrase a read. Weekly.
    google_rank_refresh_days: int = 7
    google_rank_depth: int = 30
    google_rank_max_phrases_per_run: int = 200  # at most about $0.36 a run
    google_rank_daily_budget: int = 300  # searches a day (a second stop, in Redis)
    google_rank_poll_seconds: int = 600  # the standard queue answers in about 5 minutes; a phrase still queued is read again the next day

    # Amazon reviews (app/connectors/amazon_reviews.py): the most recent reviews of the best-selling listing of a client phrase, read by the
    # API worker into "what buyers say" on the Discover page (docs/SENTIMENT_PLAN.md). Apify axesso_data/amazon-reviews-scraper charges $0.0009 a
    # review (measured 2026-10-30), so a phrase costs about $0.036 and is read every 60 days (owner, 2026-10-30: was $0.20 a month with junglee). The Admin switch `amazon_reviews` is seeded OFF
    # by migration 0064: nothing is bought until an admin turns it on in Admin -> Sources, and turning it off stops it at once.
    amazon_reviews_enabled: bool = True
    amazon_reviews_per_phrase: int = 40
    amazon_reviews_refresh_days: int = 60
    amazon_reviews_max_phrases_per_run: int = 5  # at most about $1 a run
    amazon_reviews_daily_budget: int = 200  # reviews a day across all runs (a second stop, in Redis)
    amazon_reviews_min_listing_reviews: int = 100  # a listing with fewer reviews is not read: too few to say anything
    amazon_reviews_timeout_seconds: int = 150  # the Actor keeps crawling after it has its reviews; its 20 came in 40 seconds, then it stalled for 8 minutes

    # Amazon US Best Sellers charts (app/connectors/amazon_bestsellers.py): what sells across the market, for "best sellers in your market".
    # Apify s-r/amazon-bestsellers charges $3 per 1,000 products and $0.002 a run (measured 2026-10-11), so all 22 charts at 30 products,
    # read about weekly, cost about $2 a week. Off until AMAZON_BESTSELLERS_ENABLED=true on the server; Admin switch `amazon_bestsellers`.
    # Weekly posts of the approved e-commerce creators (app/connectors/creator_tracking.py, tracked_creators). About $2 a week for 100
    # creators a platform x 3 posts on TikTok, Instagram and YouTube (owner's choice, 2026-10-14). Off until CREATOR_TRACKING_ENABLED=true.
    creator_tracking_enabled: bool = False
    creator_tracking_refresh_days: int = 6
    creator_tracking_posts: int = 3
    creator_tracking_max_per_platform: int = 150  # creators read per platform per run

    amazon_bestsellers_enabled: bool = False

    # Meta Ad Library (app/connectors/meta_ad_library.py): the brands running Facebook and Instagram ads for each client phrase, in the
    # server's country, through treg at about $0.002 a search. Daily, but only phrases whose last search is `meta_ads_refresh_days` old, so
    # each is read about weekly. Off unless META_ADS_ENABLED and the Admin switch `meta_ads` (seeded OFF, migration 0104).
    meta_ads_enabled: bool = False
    treg_token: str = ""  # a treg team token (treg.to): the call is billed to its prepaid balance
    meta_ads_refresh_days: int = 6
    meta_ads_max_phrases_per_run: int = 50  # at most about $0.10 a run
    meta_ads_daily_search_budget: int = 50  # searches a day across all runs (a second stop, in Redis)
    meta_ads_timeout_seconds: float = 60.0

    # Firecrawl Cloud: only Flipkart's fallback for a refused page now (flipkart_firecrawl_fallback). The competitor store reads moved
    # to the product scraper on 2026-11-06 (its adapters/stores.py, with their credit budgets); this engine loads what it publishes.
    firecrawl_api_key: str = ""
    firecrawl_timeout_seconds: int = 45
    # Flipkart category listings (app/connectors/flipkart.py): India only, off unless FLIPKART_COLLECTOR_ENABLED and the Admin switch `flipkart`.
    # Each category page is read about weekly; the default list is the owner's India version 1 categories (2026-10-27), checked 2026-10-28.
    flipkart_collector_enabled: bool = False
    flipkart_refresh_days: int = 6
    flipkart_page_gap_seconds: float = 2.0  # rule 3: one request at a time, at least this far apart
    flipkart_firecrawl_fallback: bool = True  # a refused page is tried once through Firecrawl (1 credit) when FIRECRAWL_API_KEY is set
    flipkart_categories_json: str = json.dumps([
        {"query": "Women's kurtas and kurtis", "url": "https://www.flipkart.com/womens-kurtas-kurtis/pr?sid=clo,cfv,cib,rkt"},
        {"query": "Women's sarees", "url": "https://www.flipkart.com/womens-sarees/pr?sid=clo,8on,zpd,9og"},
        {"query": "Men's t-shirts", "url": "https://www.flipkart.com/mens-tshirts/pr?sid=clo,ash,ank,edy"},
        {"query": "Home decor", "url": "https://www.flipkart.com/home-decor/pr?sid=arb"},
        {"query": "Beauty and grooming", "url": "https://www.flipkart.com/beauty-and-grooming/pr?sid=g9b"},
        {"query": "Makeup", "url": "https://www.flipkart.com/beauty-and-grooming/makeup/pr?sid=g9b,ffi"},
    ])
    # The product scraper's daily feed (app/connectors/scrape_feed.py): days it published to s3://<bucket>/scrape/<source>/dt=<day>/,
    # read once their _SUCCESS exists. Off unless SCRAPE_FEED_ENABLED and the Admin switch `scrape_feed` (seeded OFF, migration 0096).
    # US only: the scraper reads US pages. SCRAPE_FEED_DIR reads a local copy instead of S3 (local compose, tests).
    scrape_feed_enabled: bool = False
    scrape_feed_bucket: str = ""  # empty = raw_archive_bucket (the same bucket)
    scrape_feed_prefix: str = "scrape"
    scrape_feed_dir: str = ""
    scrape_feed_sources: str = "amazon_charts,amazon_products,youtube_search,pinterest_trends,search,meta_ads,site_bestsellers,social_profiles,signals,stores"
    scrape_feed_lookback_days: int = 3  # re-read the last few days: a late or re-published day is picked up, rows are idempotent
    amazon_bestsellers_refresh_days: int = 6
    amazon_bestsellers_per_list: int = 30  # the Actor takes at most 60
    amazon_bestsellers_max_lists_per_run: int = 30  # at most about $3 a run
    amazon_bestsellers_daily_budget: int = 1000  # products a day across all runs (a second stop, in Redis)
    amazon_bestsellers_timeout_seconds: int = 120

    # E-commerce news for the clients' News page (app/connectors/news_rss.py). Public RSS
    # feeds, free; on by default. Every default was fetched live by this service on 2026-10-04.
    # Feeds that answered 403/429 (Practical Ecommerce, Retail TouchPoints, Chain Store Age,
    # Search Engine Land, RetailWire, E-Commerce Times, and Retail Gazette from 2026-10-08)
    # block automated reads and are deliberately not listed.
    news_connector_enabled: bool = True
    # The US list; another market reads its own (MARKETS below).
    news_feeds_json: str = json.dumps(
        [
            {"name": "Modern Retail", "url": "https://www.modernretail.co/feed/"},
            {"name": "Retail Dive", "url": "https://www.retaildive.com/feeds/news/"},
            {"name": "Digital Commerce 360", "url": "https://www.digitalcommerce360.com/feed/"},
            {"name": "PYMNTS", "url": "https://www.pymnts.com/category/news/ecommerce/feed/"},
            {"name": "Glossy", "url": "https://www.glossy.co/feed/"},
            {"name": "Supply Chain Dive", "url": "https://www.supplychaindive.com/feeds/news/"},
        ]
    )

    # --- cross-connector ----------------------------------------------------
    # The one market this server collects for (a key of MARKETS below): every collector's country, language and Amazon site.
    market: str = "US"
    # Which versioned query sets the social collectors search (app/query_sets.py).
    # CSV of category keys; "generic" = the original six seeds.
    ingestion_query_categories: str = "generic"
    # Producer-side kill switch: skip collecting any source an admin has
    # disabled in Admin -> Sources (trend_sources.enabled), so disabling a
    # paid source stops the spend, not just the consumption. Set False only
    # to collect regardless of the admin toggle.
    respect_admin_source_toggle: bool = True
    # S3 bucket for the raw data archive (app/raw_archive.py). Empty = off.
    raw_archive_bucket: str = ""

    def news_feeds(self) -> list[dict]:
        return list(MARKET.news_feeds) or json.loads(self.news_feeds_json)


@dataclass(frozen=True)
class Market:
    location_code: int  # DataForSEO's code for the country
    google_geo: str  # Google Trends
    google_hl: str
    google_tz: int  # pytrends: minutes behind UTC
    amazon_language: str  # DataForSEO's Amazon language, which also picks the Amazon site
    amazon_domain: str
    tiktok: bool  # TikTok is banned in India (since 2020): nothing to collect there
    news_feeds: tuple[dict, ...] = ()
    currency: str = "USD"  # the currency competitor store prices must be in; a reading in another is dropped (2026-10-25 probe)
    locale_tokens: tuple[str, ...] = ("/us/", "/en-us/", "/en/us/")  # an international store's pages for this market contain one of these
    google_language: str = "en"  # DataForSEO's Google language for the market's country (google.com, google.co.in)


MARKETS = {
    "US": Market(2840, "US", "en-US", 360, "en_US", "www.amazon.com", tiktok=True),
    # Each feed read 10+ items on 2026-10-17.
    "IN": Market(2356, "IN", "en-IN", -330, "en_IN", "www.amazon.in", tiktok=False, currency="INR", locale_tokens=("/in/", "/en-in/", "/en/in/"), news_feeds=(
        {"name": "ET Retail", "url": "https://retail.economictimes.indiatimes.com/rss/topstories"},
        {"name": "ET Retail E-commerce", "url": "https://retail.economictimes.indiatimes.com/rss/e-commerce"},
        {"name": "Inc42", "url": "https://inc42.com/feed/"},
        {"name": "YourStory", "url": "https://yourstory.com/feed"},
        {"name": "Entrackr", "url": "https://entrackr.com/rss"},
    )),
}

settings = Settings()
if settings.market not in MARKETS:
    raise RuntimeError(f"Unknown MARKET {settings.market!r}, valid: {sorted(MARKETS)}")
MARKET = MARKETS[settings.market]
