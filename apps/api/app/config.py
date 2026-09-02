from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Runtime connection — RLS-bound app_user role (BR-009). Never the superuser.
    database_url: str = "postgresql+asyncpg://app_user:app_user_local_pw@localhost:5432/trend_intel"
    # Migration-only connection — elevated privileges (CREATE EXTENSION/ROLE, RLS setup).
    database_url_admin: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/trend_intel"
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
    anthropic_api_key: str = ""
    # Rolling alias rather than a dated snapshot — fine for a cheap, fast
    # classification/extraction task like extract_attributes(); pin to a
    # dated model instead once scoring determinism matters (Sprint 5-6+).
    anthropic_model: str = "claude-3-5-haiku-latest"
    clerk_secret_key: str = ""
    # Clerk Frontend API URL (e.g. https://your-app.clerk.accounts.dev) — used
    # to build the JWKS endpoint for verifying real Clerk session tokens.
    # Unset until a Clerk application exists; verify_clerk_token() fails
    # loudly (503) rather than silently accepting anything when it's empty.
    clerk_issuer: str = ""
    # Signs our own short-lived app session token (org_id + role claims),
    # issued after a Clerk/dev identity is verified — see app/auth/session.py.
    # Local-dev value only; a real deployment gets this from Secrets Manager.
    app_jwt_secret: str = "local-dev-app-jwt-secret-change-me"
    app_jwt_ttl_seconds: int = 86400
    environment: str = "local"

    # Shopify connector (§9) — feature-flagged off pending a Shopify Partner
    # account + API access/licensing check (not yet obtained as of Sprint 1-2).
    # See app/connectors/shopify.py module docstring. Flip this on only once
    # shopify_access_token is real; the connector fails loudly otherwise,
    # same "no fake success" pattern as Clerk/Anthropic.
    shopify_connector_enabled: bool = False
    shopify_access_token: str = ""
    shopify_shop_domain: str = ""

    # Google Trends / Reddit connectors (§12) — both have real, working
    # fetch logic (app/connectors/google_trends.py, app/connectors/reddit.py)
    # as of the ingestion unstubbing pass; both still default OFF because
    # turning either on is a real decision the operator makes deliberately,
    # not something this code should default to. Google Trends: no official
    # public API exists — pytrends scrapes Google's own web UI, real ToS
    # exposure at volume, but genuinely free and needs no account. Reddit:
    # real OAuth2 (client_credentials grant, read-only, no user login) —
    # needs a free app registered at reddit.com/prefs/apps, but Reddit's
    # 2023 API terms changed pricing/commercial-use rules, worth reviewing
    # before this scales inside a paid product (see reddit.py's docstring).
    google_trends_connector_enabled: bool = False
    reddit_connector_enabled: bool = False
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    # Reddit requires a descriptive, ideally-unique User-Agent on every
    # request — a generic/shared one risks being rate-limited alongside
    # every other deployment using the same default. Override this with
    # something naming your own app once you register one.
    reddit_user_agent: str = "trend-intelligence-platform-ingestion/0.1"

    # Trend detection thresholds (§12-13, BR-001/BR-002). Named settings
    # rather than a versioned scoring_rules table — that table (Sprint 5-6)
    # is specifically for TrendStrength/ClientRelevance's scoring formulas;
    # these are structural detection/merge thresholds, a different concern.
    trend_min_sources: int = 2  # BR-001: promote a cluster only once >= this many distinct sources report it
    trend_min_signals: int = 5  # BR-001: ...and only once >= this many total signals are in the cluster
    # 0.65, not a rounder-looking 0.80 — empirically calibrated against
    # bge-small-en-v1.5 (app/llm.py), not guessed. Genuinely different
    # sentences about the same real-world topic (not paraphrases of each
    # other) landed at 0.65-0.82 pairwise cosine similarity in
    # scripts/ingestion_detection_smoke_test.py's seed data, while unrelated
    # topics topped out at 0.58 — a guessed 0.80 clustering threshold
    # promoted zero trends from clearly-related signals the first time this
    # ran for real. 0.65 sits just above that noise ceiling with margin.
    trend_cluster_similarity_threshold: float = 0.65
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
    # §18's source_confirmation input: distinct sources / max_expected,
    # capped at 1. The spec names this input but never gives a value for
    # max_expected_sources — chosen here as a documented assumption, not
    # given by the source document.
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
    # failures". Only meaningfully exercised by the seed-list sources this
    # sprint (see TrendSource's docstring on why google_trends/reddit stay
    # env-flag-gated regardless) — a documented default, not a spec'd number.
    trend_source_max_consecutive_failures: int = 3


settings = Settings()
