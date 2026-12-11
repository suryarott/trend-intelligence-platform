from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The app session secret's local-dev default. It is in this file, so anyone who has read the code could sign a session token for any
# organization and role with it: outside ENVIRONMENT=local the settings refuse to load with it (2026-10-25, production ran on it).
DEV_APP_JWT_SECRET = "local-dev-app-jwt-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Runtime connection — RLS-bound app_user role (BR-009). Never the superuser.
    database_url: str = "postgresql+asyncpg://app_user:app_user_local_pw@localhost:5432/trend_intel"
    # Migration-only connection — elevated privileges (CREATE EXTENSION/ROLE, RLS setup).
    database_url_admin: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/trend_intel"
    # AWS only: the RDS-managed master secret (Secrets Manager). RDS rotates
    # that password every 7 days, so a copy in infra/.env goes stale (it did,
    # 2026-09-30, and migrations failed). When set, migrations read the
    # current one at run time instead — see migration_database_url().
    master_db_secret_arn: str = ""
    # Sprint 9: a THIRD, narrowly-scoped connection for the small number of
    # genuinely cross-tenant admin reads (e.g. every org's product count for
    # Admin Client Management) — see app/models.py's module docstring and
    # migration 0013 for why this can't just be app_user (RLS-bound, one org
    # per request by design) or database_url_admin (superuser — running app
    # code as it would silently bypass RLS everywhere, not just here, the
    # exact thing Sprint 0's two-role split exists to prevent). app_admin is
    # NOSUPERUSER, BYPASSRLS, SELECT-only — see app/db.py::get_admin_db().
    database_url_platform_admin: str = "postgresql+asyncpg://app_admin:app_admin_local_pw@localhost:5432/trend_intel"
    redis_url: str = "redis://localhost:6379/0"
    # Which LLMClient get_llm_client() (app/llm.py) constructs — "gemini" (default; production), "openrouter" or "ollama" (free, self-hosted, no
    # external network). The Anthropic client was removed 2026-10-08: no key was ever set on production.
    #
    # Previously supported "groq" (hosted, free-tier Llama/gpt-oss models)
    # — removed 2026-09-22 after Groq's API started returning a
    # Cloudflare-level "403 Access denied" for this account (confirmed
    # from both the host machine and inside the containers; not a code bug
    # or something this codebase can fix). Rather than depend on a third
    # party's uptime/network policy again, "ollama" runs entirely inside
    # the docker-compose network — no API key, no external call, nothing
    # that can be blocked upstream.
    llm_provider: str = "gemini"
    # The `ollama` service's address on the docker-compose network (see
    # infra/docker-compose.yml) — not localhost, since this is called from
    # the api/worker containers, not the host.
    ollama_base_url: str = "http://ollama:11434"
    # granite4.1:3b (IBM, Apache 2.0) — chosen for this stack's tight RAM
    # budget (host measured at ~1.5GB free — see the 2026-09-22 session
    # that added this provider): a 3B model is one of the smallest
    # entries Ollama tags as tool-calling-capable, small enough to load
    # and unload per job rather than sit permanently resident. A larger
    # model (qwen2.5:7b-instruct, better quality) is a reasonable upgrade
    # once more RAM is available — swap this one setting, no code change.
    ollama_model: str = "granite4.1:3b"
    # How long Ollama keeps the model loaded in memory after the last
    # request before unloading it. Originally 30s, raised to 2m after a
    # live run (2026-09-22) showed 30s was too aggressive: a single
    # classify_trends_task/map_products_to_trends_task pass makes several
    # calls with real work (embedding, DB writes) between them, so a 30s
    # window meant the model kept unloading and cold-reloading (~2.1GB off
    # disk) mid-run, adding enough latency to fail at least one call
    # outright. 2m comfortably spans one job's own burst of calls while
    # still unloading well before the next scheduled beat run (30min-2hr
    # away) — the resource-conscious "on-demand" profile is about not
    # sitting loaded between runs, not about surviving every gap within one.
    ollama_keep_alive: str = "2m"
    # OpenRouter (LLM_PROVIDER=openrouter) — a hosted, OpenAI-compatible
    # tool-calling API, added 2026-09-22 as a third provider option
    # alongside Anthropic/Ollama.
    openrouter_api_key: str = ""
    # nex-agi/nex-n2.5-pro:free — genuinely $0 (confirmed against
    # OpenRouter's own /api/v1/models pricing, prompt=0/completion=0),
    # unlike the originally-added openai/gpt-oss-120b (real, if tiny,
    # per-token cost — see git history). Deliberately a *testing* default:
    # OpenRouter's free-tier models carry a 20 req/min / 200 req/day cap
    # and no uptime guarantee, acceptable for this stack's current
    # low-volume pipeline runs but not something to rely on in production
    # — switch to a paid model (openai/gpt-oss-120b, or Anthropic) before
    # a real pilot.
    #
    # qwen/qwen3.8-27b:free was tried first (also genuinely free, and this
    # codebase's own research flagged Qwen models as strong tool-callers)
    # but its upstream provider was returning a hard 429
    # "temporarily rate-limited upstream" for every request when this was
    # verified live (2026-09-22) — a shared free model can be globally
    # saturated by OTHER OpenRouter users, not just this account's own
    # usage. nex-n2.5-pro passed all 6 LLMClient methods live (one
    # transient 525 on the first canonicalize() attempt, succeeded on
    # retry — consistent with "no uptime guarantee", not a bug); swap
    # this value if it later degrades the same way.
    # 2026-10-04: OpenRouter withdrew the free tier of nex-n2.5-pro (404 "unavailable for free,
    # use nex-agi/nex-n2.5-pro"), which is why this is now the paid slug: ~$0.075/M input,
    # $0.25/M output tokens (about $0.0001 a call). It is the backup behind Gemini
    # (LLM_PROVIDER=gemini), so a free shared model that can vanish is the wrong choice here.
    #
    # 2026-10-08: it is the backup behind Gemini, and the paid slug answered on the server (HTTP 200) while the dev
    # container still carried an old ":free" setting that returned the 404. Tested through the real client (classify, canonicalize,
    # extract_attributes, label_comments), with the output limit raised to 3000 tokens because reasoning models spent the old 600 on
    # thinking and never made the function call: nvidia/nemotron-3-super-120b-a12b:free and nvidia/nemotron-3.5-lightning:free
    # passed all four (6 of 6 review labels); the others passed the short calls only. Free models are rate limited by their upstream
    # providers (many 429s that day), so OpenRouter is given an ordered list: it moves to the next model when one is retired,
    # rate limited or down. The paid slug is last, so it costs money only when both free models fail. Free endpoints may log prompts.
    # 2026-11-15: nvidia/nemotron-3-super-120b-a12b:free is retired (404 "unavailable for free"); lightning:free still answers and put
    # all 9 products of a category check in the right category, 3 times out of 3.
    openrouter_model: str = "nvidia/nemotron-3.5-lightning:free"
    openrouter_fallback_models: str = "nex-agi/nex-n2.5-pro"  # CSV, tried in order after openrouter_model; at most 3 in all
    # Google Gemini (LLM_PROVIDER=gemini) — the paid hosted option. "gemini-3.8-flash" is
    # what the rolling alias gemini-flash-latest resolved to on 2026-10-04; pinned so a
    # new Google release can't silently change the answers the scores depend on.
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    # Hidden "thinking" tokens allowed per call (billed). 0 = off: right for short structured extraction.
    gemini_thinking_budget: int = 0
    # Hosted model calls (Gemini, and the OpenRouter backup) allowed per UTC day across the API, worker and beat; past it the call
    # is refused and the caller degrades as for a failed call (app/llm.py::_check_daily_limit). 0 = no limit. Production made about
    # 720-890 a day in October 2026; 2,000 was the owner's choice (2026-10-25).
    llm_daily_call_limit: int = 2000
    clerk_secret_key: str = ""
    # Clerk Frontend API URL (e.g. https://your-app.clerk.accounts.dev) — used
    # to build the JWKS endpoint for verifying real Clerk session tokens.
    # Unset until a Clerk application exists; verify_clerk_token() fails
    # loudly (503) rather than silently accepting anything when it's empty.
    clerk_issuer: str = ""
    # Signs our own short-lived app session token (org_id + role claims),
    # issued after a Clerk/dev identity is verified — see app/auth/session.py.
    # Local-dev value only; any other environment must set APP_JWT_SECRET (see _refuse_dev_secret_outside_local).
    app_jwt_secret: str = DEV_APP_JWT_SECRET
    app_jwt_ttl_seconds: int = 86400
    environment: str = "local"

    # Comma-separated list — CORSMiddleware needs a literal list, not a
    # wildcard, since allow_credentials=True (browsers reject "*" combined
    # with credentialed requests). Local dev's default covers the one
    # origin that matters there; a real deployment sets this to its actual
    # frontend origin(s) via env, not by editing this default.
    cors_allowed_origins: str = "http://localhost:3000"
    # The web app's own address, for links in emails (digest, admin alerts), e.g. https://app.trendintel.org. Empty: the first
    # CORS origin, which on a real deployment is the web app (app/email.py::app_url).
    web_app_url: str = ""

    # slowapi limit strings ("N/interval") — see app/rate_limit.py. Applied
    # per-client-IP (get_remote_address). The auth endpoints get a tighter
    # limit than the API-wide default since they're the brute-force/
    # credential-stuffing surface; everything else shares the default.
    rate_limit_default: str = "200/minute"
    rate_limit_auth: str = "20/minute"

    # Resend (app/email.py) — real email delivery for alert/report
    # channels, added 2026-09-24 to close the gap app/tasks/alerts.py and
    # app/tasks/reports.py previously handled by honestly recording
    # status="failed". Empty by default, same "fail loudly, don't fake
    # success" pattern as every other unconfigured integration in this
    # codebase (Shopify, Clerk) — email delivery stays a recorded failure,
    # not silently skipped, until both of these are set.
    resend_api_key: str = ""
    email_from_address: str = ""

    # WhatsApp Cloud API (app/whatsapp.py) — the weekly brief on WhatsApp, sent as an approved template (docs/WHATSAPP_TEMPLATE.md).
    # From Meta's WhatsApp Manager: a permanent System User access token and the sending number's Phone Number ID. Empty: WhatsApp
    # delivery is recorded as failed ("not configured"), never faked.
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_template_name: str = "weekly_buy_brief"
    whatsapp_template_language: str = "en"
    # Pinned so a new Graph API release cannot change behaviour silently; Meta supports each version for about two years.
    whatsapp_graph_api_version: str = "v23.0"

    # Shopify connector (§9) — feature-flagged off pending a Shopify Partner
    # account + API access/licensing check (not yet obtained as of Sprint 1-2).
    # See app/connectors/shopify.py module docstring. Flip this on only once
    # shopify_access_token is real; the connector fails loudly otherwise,
    # same "no fake success" pattern as Clerk/Anthropic.
    shopify_connector_enabled: bool = False
    shopify_access_token: str = ""
    shopify_shop_domain: str = ""
    # Sprint 13 (docs/FORECASTING_ENGINE_PLAN.md) — orders sync. One
    # access token/shop domain configured per deployment (the pattern
    # above already established, not new here) means this connector's
    # data belongs to exactly one org; unlike Shopify's own credentials,
    # this has no external gate to wait on — it's just "which of our
    # organizations rows is this pilot's" — but it stays required (no
    # default) rather than silently guessing wrong and mis-attributing
    # a pilot's real sales data to the wrong tenant.
    shopify_organization_id: str = ""

    # Per-client Shopify (migration 0040): our own Shopify app, installed by
    # each client from the Sales Data screen via OAuth. Create the app in
    # Shopify's Dev Dashboard (scopes read_orders, read_products, read_inventory
    # for the daily stock levels; request read_all_orders for history older
    # than 60 days), set its redirect URL
    # to <web origin>/integrations/shopify/callback, and put its client
    # id/secret here. Empty = the "Connect Shopify" button explains it isn't
    # set up on this deployment.
    shopify_app_client_id: str = ""
    shopify_app_client_secret: str = ""
    shopify_app_redirect_url: str = ""  # e.g. https://app.trendintel.org/integrations/shopify/callback
    shopify_app_scopes: str = "read_orders,read_products,read_inventory"
    shopify_api_version: str = "2026-07"
    # Fernet key for integration tokens at rest (app/crypto.py). Generate with
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Losing it means every client must reconnect; rotating it needs re-encryption.
    integration_encryption_key: str = ""

    # DataForSEO Merchant API — product enrichment (pictures, specs, market
    # prices from Google Shopping; app/connectors/dataforseo_merchant.py).
    # Same account as apps/forecasting-engine. Empty = the "Find on Google
    # Shopping" button explains it isn't set up.
    dataforseo_login: str = ""
    dataforseo_password: str = ""
    # 2 = ~1 minute, $0.002/task (seen live); 1 = up to ~45 minutes, half price.
    dataforseo_merchant_priority: int = 2
    # Each enrichment is at most 2 tasks (search + details), so 50/day caps
    # one org at ~$0.20/day at priority 2.
    dataforseo_merchant_enrichments_per_org_per_day: int = 50
    # On-demand scrape jobs (app/scrape_jobs.py): live marketplace reads a client's new products start, per day; the same cap as above.
    scrape_jobs_per_org_per_day: int = 50
    # The product scraper's job API (product-scraper backend/jobs_api.py), e.g. https://<scraper domain>/api/jobs, and the shared
    # SCRAPER_JOBS_SECRET it signs with. Both unset: no on-demand job is queued.
    scraper_jobs_url: str = ""
    scraper_jobs_secret: str = ""
    # Market Research (Google Trends via DataForSEO, $0.011 per report): the
    # same search by the same org inside the cache window is read back free;
    # 20 new reports a day caps one org at ~$0.22/day.
    research_reports_per_org_per_day: int = 20
    # Ask (POST /ask, app/ask_answer.py): questions an organisation may have answered by the model a day; refused ones don't count.
    ask_per_org_per_day: int = 30
    research_cache_hours: int = 24
    # Competitor pricing (docs/COMPETITOR_PRICING_PLAN.md): a Google Shopping search per
    # tracked product's phrase, $0.002 each, shared between clients that track the same phrase.
    # Kill switch: off stops new checks and the hourly planner (readings already stored still show).
    # The analysis that runs when a client uploads their products (app/tasks/onboarding.py).
    onboarding_pipeline_enabled: bool = True
    onboarding_budget_usd: float = 3.0  # the most one run may spend on paid data in all
    # A client (or a script, or a bug) must not be able to start paid runs without limit: each client may start this many in 24 hours,
    # and all clients together are refused once the last 24 hours' runs have spent (a running one counted at its full budget) this much.
    onboarding_runs_per_day: int = 3
    onboarding_daily_budget_usd: float = 10.0
    onboarding_social_budget_usd: float = 2.0  # of which the Apify (social) part, also bounded by the account's monthly budget
    onboarding_video_keywords: int = 15  # phrases that also get a sample of the last week's TikTok and YouTube videos (a virality score reads them)
    onboarding_videos_per_phrase: int = 8  # of each platform: about $0.064 a phrase, so about $1 for 15 phrases
    onboarding_max_keywords: int = 40
    onboarding_engine_timeout_seconds: int = 1200  # the social pull is the slow one: about 5 minutes for 15 phrases now, 15+ before
    # Where the two engines listen. Empty = this app's Redis URL with the engine's database index (ingestion /1, forecasting /2).
    competitor_pricing_enabled: bool = True
    # Markets switched on, comma separated (app/pricing_markets.py). The phase 0 data check passed
    # in US, UK, IN and DE; the US launches first, the others are switched on one at a time.
    competitor_pricing_markets: str = "US"
    # The one market this server collects for, US or IN (app/pricing_markets.py HOME): new clients' country and currency,
    # the Amazon site, the Google Shopping product match and the default research location. The engines have the same setting.
    market: str = "US"
    # Billing (app/billing.py): the provider follows MARKET, Stripe for US and Razorpay for IN. BILLING_PLAN_PRICES maps each plan a
    # client can buy to the provider's id for it: Stripe price ids (price_...) or Razorpay plan ids (plan_...), e.g.
    # "starter=price_1,growth=price_2,scale=price_3". Empty: the Billing page shows the plans but cannot take a payment.
    billing_plan_prices: str = ""
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""  # whsec_..., of the endpoint pointed at /billing/webhooks/stripe
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""  # the secret set on the webhook pointed at /billing/webhooks/razorpay
    # Hard stop on paid searches per day across all clients (200 = $0.40/day at most).
    price_checks_per_day: int = 200
    # Competitor stock (app/tasks/stock_checks.py): the 3 cheapest competitor listings of each followed product, looked up about weekly
    # ($0.002 each, probed 2026-10-14), so about $0.006 a followed product a week. Off with competitor_pricing_enabled too.
    competitor_stock_checks_enabled: bool = True
    stock_checks_per_day: int = 300
    # Competitor stores read through Firecrawl (app/competitor_stores.py). A store product matches a client's product when its title holds
    # this share of the product's title words; a matched product's price falling by this percent between two reads is an event. Not
    # scoring inputs, so config rather than scoring_rules.
    competitor_store_match_min: float = 0.6
    competitor_store_price_drop_pct: float = 10.0
    # What the clients' catalogues ask the collectors to search (app/tasks/client_keywords.py):
    # at most this many phrases per client, and this many in the shared pool (shared
    # round-robin across clients). The DataForSEO collector takes the whole pool in one
    # call (~$0.00012 a keyword); Apify and Google Trends cap themselves per run.
    client_seed_keywords_per_org: int = 25
    client_seed_keywords_total: int = 100
    # The day's search phrases as a CSV for the product scraper (app/tasks/keyword_export.py): under this prefix in
    # RAW_ARCHIVE_BUCKET, or under KEYWORD_EXPORT_DIR when that is set (local). At most this many rows.
    keyword_export_prefix: str = "output/keywords"
    keyword_export_dir: str = ""
    keyword_export_limit: int = 300
    # The approved competitor stores as JSON for the product scraper (app/tasks/store_export.py), the same way: under this prefix in
    # RAW_ARCHIVE_BUCKET, or under store_export_dir locally.
    store_export_prefix: str = "output/stores"
    store_export_dir: str = ""
    # Approve competitor stores by themselves (app/tasks/store_discovery.py): Shopify stores that clients named or that sell in the
    # market's Google Shopping results. False leaves every approval to an admin.
    stores_auto_approve: bool = True
    # Rank tracker (app/rank_tracking.py): phrases a client may add to track beyond its products' own phrases.
    tracked_keywords_per_org: int = 50
    rank_new_phrases_total: int = 500  # at most this many new phrases published for the Amazon collector, across all clients
    google_rank_phrases_total: int = 500  # at most this many phrases published for the Google rank collector, across all clients
    # S3 bucket for the raw data archive (app/raw_archive.py). Empty = off.
    raw_archive_bucket: str = ""

    # Google Trends / Reddit connectors moved out of this service entirely as of the ingestion-engine
    # split (§12) — see apps/ingestion-engine/. This service no longer holds
    # Reddit credentials or knows how to reach any external source at all;
    # it only reads what that service stages (staged_raw_signals,
    # migration 0017) via app/tasks/staged_ingestion.py.

    # Trend detection thresholds (§12-13, BR-001/BR-002). Named settings
    # rather than a versioned scoring_rules table — that table (Sprint 5-6)
    # is specifically for TrendStrength/ClientRelevance's scoring formulas;
    # these are structural detection/merge thresholds, a different concern.
    trend_min_sources: int = 2  # BR-001: promote a cluster only once >= this many distinct sources report it
    trend_min_signals: int = 5  # BR-001: ...and only once >= this many total signals are in the cluster
    # 0.80 for signals embedded as app/signal_text.py's topic_text() (2026-10-11). The earlier 0.65 was calibrated on
    # the clean seed sentences of scripts/ingestion_detection_smoke_test.py, where unrelated topics topped out at
    # 0.58; real social and search text sits higher (two random social posts average 0.55-0.68, and 46% of random
    # signal pairs passed 0.65 although only 2% shared a topic), and at 0.65 production folded 73% of its 1,768 signals into one group. Re-measured on those
    # signals with the search term that found each as the topic, clustering as detect_trends does it:
    #   bar   groups with >=5 signals and >=2 kinds of source   signals they hold   share on the group's main topic
    #   0.70  31   90%   0.61
    #   0.75  40   76%   0.76
    #   0.78  34   61%   0.85
    #   0.80  29   47%   0.89   <- chosen: purity stops improving beyond it, only coverage falls
    #   0.82  23   31%   0.89
    # Signals that do not reach a group wait unclustered and are tried again on every run. Tuned on one probe corpus
    # (65 product keywords, two thirds Google Trends), so re-check it once real client signals arrive.
    trend_cluster_similarity_threshold: float = 0.80
    trend_auto_merge_similarity_threshold: float = 0.90  # BR-002: >= this + matching category auto-merges
    trend_merge_review_similarity_threshold: float = 0.75  # below this, don't even queue for review
    # §14's exact number: below this self-reported confidence (see
    # LLMClient.classify()'s docstring on why it's self-reported, not a true
    # softmax score), a trend's classification is flagged for admin review
    # rather than trusted outright.
    trend_classification_confidence_review_threshold: float = 0.55

    # §17/BR-005: a trend_product_mapping row is created only once
    # product_trend_match_score >= this. The 0.5/0.3/0.2 weights that
    # compute match_score itself aren't listed here — unlike this
    # threshold and §18/§19's scoring weights, the source document never
    # flags them "[ASSUMPTION, configurable]", so they stay fixed
    # constants in app/tasks/mapping.py rather than another setting.
    trend_product_mapping_threshold: float = 0.45
    # Stricter for a client's market ideas (app/market_watchlist.py): they carry
    # no attribute overlap, and at 0.45 the local embedding model matched
    # sandals to lifting straps. Measured 2026-10-04 on the dev trends: the
    # same-meaning match scored 0.62, loosely related ones 0.47-0.53.
    market_idea_mapping_threshold: float = 0.58
    # A product also needs this much MEANING in common with the trend, whatever its category and attribute credit.
    # Unrelated pairs already score about 0.59 on meaning alone (embedding noise floor; 99% of all trend/product pairs
    # pass 0.45 and the category credit of 0.2 did the rest), which let a generic fitness trend match yoga mats,
    # resistance bands and jump ropes at 0.54-0.58. Measured 2026-10-11 on the 46 production products and the 29 clean
    # groups: the matching group scored 0.82-0.97 (camping tent 0.85, pickleball paddles 0.89, slide sandals 0.92),
    # related-but-different ones 0.65-0.78, and only 8% of pairs reached 0.70.
    trend_product_min_semantic: float = 0.75
    # §18's source_confirmation input: distinct sources / max_expected,
    # capped at 1. The spec names this input but never gives a value for
    # max_expected_sources — chosen here as a documented assumption, not
    # given by the source document.
    # Since scoring_rules v3.1 this is the DEFAULT only: a rule version's
    # "calibration" group overrides it (versioned, set in Admin -> Scoring Rules).
    trend_strength_max_expected_sources: int = 5
    # §18's velocity input is spec'd as "0-1 normalized" but the source
    # document gives no normalization formula — velocity_7d itself is a
    # signals/day rate with no natural ceiling. Chosen reference scale:
    # trend_min_signals per day counts as "fully strong" velocity (1.0);
    # a documented assumption, not a given.
    trend_strength_velocity_reference: float = 5.0
    # §18's volatility_penalty: variance of week-over-week volume. Computed
    # as a coefficient of variation (std/mean) over this many trailing
    # weeks of trend_metrics, clamped to [0,1] — the spec names the input
    # but not this specific normalization.
    trend_strength_volatility_window_weeks: int = 8

    # §32's source_health_check: "auto-disable source after N consecutive
    # failures" — also the threshold app/tasks/staged_ingestion.py uses when
    # deciding whether an ingestion-engine source (google_trends/reddit/
    # web_scraping) looks unhealthy, since this app now only ever observes
    # those sources indirectly, through what shows up staged. A documented
    # default, not a spec'd number.
    trend_source_max_consecutive_failures: int = 3

    @model_validator(mode="after")
    def _refuse_dev_secret_outside_local(self) -> "Settings":
        if self.environment != "local" and self.app_jwt_secret in ("", DEV_APP_JWT_SECRET):
            raise ValueError(
                f"APP_JWT_SECRET must be set to a random secret when ENVIRONMENT={self.environment!r}; "
                "the built-in default is public and would let anyone sign a session token"
            )
        return self


settings = Settings()


def migration_database_url() -> str:
    """The connection migrations use. With master_db_secret_arn set: the
    master user and current password from Secrets Manager, on the host and
    database of database_url. Otherwise database_url_admin (local, CI)."""
    if not settings.master_db_secret_arn:
        return settings.database_url_admin
    import json

    import boto3
    from sqlalchemy.engine import make_url

    secret = json.loads(
        boto3.client("secretsmanager").get_secret_value(SecretId=settings.master_db_secret_arn)["SecretString"]
    )
    url = make_url(settings.database_url).set(username=secret["username"], password=secret["password"])
    return url.render_as_string(hide_password=False)
