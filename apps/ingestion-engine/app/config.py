import json

from pydantic_settings import BaseSettings, SettingsConfigDict


class ScrapeTarget:
    """One page this service is allowed to scrape. `parser` picks which
    structured-product extractor to try (see app/scraping/products.py) —
    'jsonld' works against any site that embeds schema.org Product markup
    (common on real e-commerce sites, for their own SEO reasons); sites
    that don't need a small parser of their own, named here explicitly
    rather than guessed at with fragile CSS-selector heuristics."""

    def __init__(
        self,
        url: str,
        category: str,
        parser: str = "jsonld",
        needs_js: bool | None = None,
    ) -> None:
        self.url = url
        self.category = category
        self.parser = parser
        # None (the default for a newly-added target) means "let the
        # Router Agent decide" (app/scraping/router.py) rather than
        # "definitely not" — run_target() only calls the router when this
        # is left None, so setting it explicitly is an operator override
        # the router never second-guesses (see router.py's own docstring
        # / NFR5 in the architecture doc). A target the router finds
        # behind real bot-detection (not just needing JS) is skipped as
        # unsupported — see router.UnsupportedTargetError's own docstring
        # for why there's no third needs_antibot tier here any more.
        self.needs_js = needs_js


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
    social_counters_max_hashtags: int = 100  # the clients' own keywords first, then the fixed query sets
    social_counters_trending: bool = True  # one extra run, about $0.09, taken on Tuesdays only
    # The counters job runs every day but counts only hashtags whose last count is at least this old (or that were never counted): a
    # hashtag added on a Wednesday gets its second count 6 days later, not up to 13, and growth (which needs two counts at least 5 days
    # apart) shows a week sooner. About the same spend: each hashtag is still counted about once a week.
    social_counters_refresh_days: int = 6
    # The counters job refuses to start once the Apify account has used this much this billing month
    # (the account's own usage limit in the Apify console is a second, separate stop).
    apify_monthly_budget_usd: float = 18.0

    # The generic web scraper (Playwright + httpx). Off by default in the
    # sense that matters — SCRAPE_TARGETS_JSON ships pointed at two pages
    # on books.toscrape.com (a real site built specifically for scraping
    # practice: no robots.txt, "We love being scraped!" on every page —
    # see app/scraping/targets.py) so the pipeline is genuinely testable
    # out of the box, not because scraping an arbitrary commercial site by
    # default would ever be an appropriate thing for this code to decide
    # for you. Every other target is the operator's own robots.txt/ToS
    # call, added here explicitly — same pattern as GOOGLE_TRENDS_
    # CONNECTOR_ENABLED/REDDIT_CONNECTOR_ENABLED being the operator's own
    # switch to flip, not this code's default.
    # Off by default: the shipped targets are practice pages (books.toscrape.com), nothing a client sells, and an
    # enabled source wakes every 2 hours for nothing. Turn it on only with targets of your own in SCRAPE_TARGETS_JSON.
    scrape_connector_enabled: bool = False
    # needs_js pinned explicitly to False on both shipped targets —
    # known-static pages that don't need the Router Agent's probe request
    # on every run. Omit it on a target you add yourself to let the
    # Router Agent classify it instead (see ScrapeTarget).
    scrape_targets_json: str = json.dumps(
        [
            {"url": "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html", "category": "Mystery", "parser": "toscrape_books", "needs_js": False},
            {"url": "https://books.toscrape.com/catalogue/category/books/travel_2/index.html", "category": "Travel", "parser": "toscrape_books", "needs_js": False},
        ]
    )
    scrape_request_delay_seconds: float = 2.0

    # Amazon snapshots (app/connectors/amazon_products.py): what Amazon US shows for each client phrase, with Amazon's own rounded
    # "bought in the past month", through DataForSEO at $0.003 a phrase (docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md). Runs daily and takes
    # only the phrases whose last snapshot is `amazon_refresh_days` old, so each is read about once a week: 40 phrases is about $0.12 a
    # week. Off by default because it spends money; Admin -> Sources has a switch (platform_switches) that stops it at once.
    amazon_snapshots_enabled: bool = False
    amazon_refresh_days: int = 6
    amazon_max_phrases_per_run: int = 60  # at most about $0.18 a run
    amazon_depth: int = 50  # listings asked for per search (about 54 come back)
    amazon_daily_search_budget: int = 100  # searches a day across all runs (a second stop, in Redis)
    amazon_poll_seconds: int = 240  # how long to wait for the queued searches

    # E-commerce news for the clients' News page (app/connectors/news_rss.py). Public RSS
    # feeds, free; on by default. Every default was fetched live by this service on 2026-10-04.
    # Feeds that answered 403/429 (Practical Ecommerce, Retail TouchPoints, Chain Store Age,
    # Search Engine Land, RetailWire, E-Commerce Times) block automated reads and are
    # deliberately not listed.
    news_connector_enabled: bool = True
    news_feeds_json: str = json.dumps(
        [
            {"name": "Modern Retail", "url": "https://www.modernretail.co/feed/"},
            {"name": "Retail Dive", "url": "https://www.retaildive.com/feeds/news/"},
            {"name": "Digital Commerce 360", "url": "https://www.digitalcommerce360.com/feed/"},
            {"name": "PYMNTS", "url": "https://www.pymnts.com/category/news/ecommerce/feed/"},
            {"name": "Glossy", "url": "https://www.glossy.co/feed/"},
            {"name": "Retail Gazette", "url": "https://www.retailgazette.co.uk/feed/"},
            {"name": "Supply Chain Dive", "url": "https://www.supplychaindive.com/feeds/news/"},
        ]
    )

    # --- cross-connector ----------------------------------------------------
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

    def scrape_targets(self) -> list[ScrapeTarget]:
        return [ScrapeTarget(**t) for t in json.loads(self.scrape_targets_json)]

    def news_feeds(self) -> list[dict]:
        return json.loads(self.news_feeds_json)


settings = Settings()
