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

    # Google Trends / Reddit — relocated here as-is from apps/api's
    # app/connectors/ (the ingestion-engine split). Same real connectors,
    # same reasoning for defaulting off — see each module's own docstring.
    google_trends_connector_enabled: bool = False
    reddit_connector_enabled: bool = False
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_user_agent: str = "trend-intelligence-platform-ingestion/0.1"

    # eBay (app/connectors/ebay.py) / Etsy (app/connectors/etsy.py) —
    # 2026-09-09: replaced amazon.py/tiktok.py (omkarcloud-hosted vendor
    # APIs, removed the same day as Botasaurus — see router.py's
    # docstring) with genuinely official marketplace APIs instead. Both
    # are Tier 1 (docs/DATA_ACQUISITION_TIERS.md) — no vendor scraping a
    # platform on our behalf, no bot-detection risk, just a sanctioned
    # API. Same off-by-default, operator's-own-key pattern as every
    # connector here.
    ebay_connector_enabled: bool = False
    ebay_client_id: str = ""  # "App ID", from developer.ebay.com
    ebay_client_secret: str = ""  # "Cert ID"
    etsy_connector_enabled: bool = False
    etsy_api_key: str = ""  # the "keystring" from etsy.com/developers/your-apps
    # 2026-09-11: live-verified this is actually required — Etsy's real
    # API rejects a keystring-only x-api-key header with "Shared secret
    # is required," contrary to what the ping-endpoint example in their
    # docs implied. The "shared secret" from the same app page, joined to
    # the keystring with a colon in the header (see etsy.py) — not a
    # separate OAuth flow, this endpoint is still a plain API-key call.
    etsy_api_secret: str = ""
    etsy_daily_quota: int = 10000  # Etsy's own published default: 10,000 requests/24h, 10/sec — app/quota.py enforces it

    # YouTube (app/connectors/youtube.py) — the official YouTube Data API
    # v3, not a scrape or a vendor intermediary (genuinely Tier 1 in
    # docs/DATA_ACQUISITION_TIERS.md, unlike amazon/tiktok above). Same
    # off-by-default, operator's-own-key pattern. Quota resets *daily*
    # (10,000 units/day per Google Cloud project), not monthly — see
    # app/quota.py's period="day" support, added for this connector.
    youtube_connector_enabled: bool = False
    youtube_api_key: str = ""
    youtube_daily_unit_budget: int = 500  # well under the 10,000/day free cap; raise if you add search.list (100 units/call) usage

    # Google Keyword Planner (app/connectors/keyword_planner.py) — the
    # official Google Ads API's KeywordPlanIdeaService, genuinely Tier 1
    # (docs/DATA_ACQUISITION_TIERS.md), not a scrape. More setup than any
    # other connector here: a developer token (manual Google review for
    # real/"Basic" access, not instant) plus a one-time OAuth consent flow
    # for the refresh token — see scripts/generate_google_ads_refresh_token.py
    # and the ingestion-engine README's own walkthrough. All five fields
    # below are required together; the connector refuses to run with any
    # of them blank, same as amazon.py/tiktok.py refusing on a missing key.
    keyword_planner_connector_enabled: bool = False
    keyword_planner_developer_token: str = ""
    keyword_planner_client_id: str = ""
    keyword_planner_client_secret: str = ""
    keyword_planner_refresh_token: str = ""
    # The manager (MCC) account's customer ID, digits only, no dashes —
    # authenticates *as* this account (Google Ads API's login-customer-id
    # header). keyword_planner_customer_id is the account the keyword-idea
    # query actually runs *against*; left blank, it defaults to the same
    # manager account, the common case for a solo/individual developer
    # setup where there's only the one account.
    keyword_planner_login_customer_id: str = ""
    keyword_planner_customer_id: str = ""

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
    # mediated scraping of Reddit/Instagram/TikTok/X/Facebook/YouTube/
    # Pinterest/Threads/Snapchat. The SAME risk category this codebase
    # removed amazon.py/tiktok.py over on 2026-09-09 — read that module's
    # docstring and docs/DATA_ACQUISITION_TIERS.md before enabling.
    # Pay-per-result, not a free quota: at the defaults below (50 items x
    # 8 seeded platforms, once/day) worst case is roughly $29/month —
    # beyond Apify's $5/month free credit.
    apify_connector_enabled: bool = False
    apify_api_token: str = ""  # from https://console.apify.com/settings/integrations
    apify_platforms: str = "reddit,instagram,tiktok,x,facebook,youtube,pinterest,threads,snapchat"
    # Per platform per run. X's Actor enforces a 50-tweet minimum, so it
    # uses max(this, 50) regardless.
    apify_max_items_per_platform: int = 50
    # Shared across every platform — bounds items *requested* per day,
    # not actual spend (Apify's sync endpoint returns no billing data).
    apify_daily_item_budget: int = 500
    apify_max_concurrent_runs: int = 4  # Apify's free plan caps concurrent runs at 5
    # Items the platform says were published longer ago than this are
    # dropped (already paid for, but kept out of trend detection): live,
    # "top" searches returned a 2022 YouTube video and a 2024 tweet. 0 = keep all.
    apify_max_item_age_days: int = 30
    # Hard dollar ceiling per Actor run, enforced by Apify (maxTotalChargeUsd).
    # Live, 10 Reddit items cost $0.068, so $0.50 covers ~50 items on the
    # priciest Actor while still stopping a runaway run.
    apify_max_charge_usd_per_run: float = 0.50
    # Facebook's Actor only reads public page URLs (no keyword search
    # logged-out) — page slugs, one per seed category. Real, large public
    # brand pages: brand signal, not open trend discovery. Tune per pilot.
    apify_facebook_pages: str = "nike,sephora,REI,Gymshark,hypebeast,engadget"
    # Snapchat's Actor only reads public usernames — deliberately empty
    # (platform skipped) until an operator adds real creator usernames.
    apify_snapchat_profiles: str = ""

    # Slack (app/connectors/slack.py) — official Web API, read-only bot
    # token, OPERATOR'S OWN WORKSPACE ONLY: Slack's API terms forbid
    # persistently storing, or benefiting other organizations with,
    # another organization's data. slack_team_id is that guard — the
    # connector refuses any token whose workspace (auth.test) differs.
    slack_connector_enabled: bool = False
    slack_bot_token: str = ""  # xoxb-..., from your app's "OAuth & Permissions" page
    slack_team_id: str = ""  # your own workspace's ID (T...), from auth.test
    # 12h lookback on a 6-hour schedule: overlap survives one missed run;
    # re-fetched messages dedupe on external_id at insert.
    slack_lookback_hours: int = 12
    slack_max_channels: int = 20
    slack_max_pages_per_channel: int = 5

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
    scrape_connector_enabled: bool = True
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


settings = Settings()
