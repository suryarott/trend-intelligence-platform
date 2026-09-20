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
    # Which LLMClient get_llm_client() (app/llm.py) constructs — "anthropic"
    # (default) or "groq". Added so an operator without an Anthropic key
    # (or who wants a free/open-weight-model path) can run the same
    # pipeline against Groq's hosted Llama models instead, with zero call
    # sites changed.
    llm_provider: str = "anthropic"
    groq_api_key: str = ""
    # OpenAI's own open-weight model (gpt-oss, Apache 2.0), hosted by
    # Groq — chosen over Groq's Llama offerings because Groq's model
    # catalog changes over time (llama-3.3-70b-versatile, this setting's
    # original default, returned 404 "model not found" when actually
    # tested live) and gpt-oss-120b was both available and the strongest
    # tool-calling performer in the account's catalog at verification
    # time (2026-09-20) — confirm against `groq.AsyncGroq(...).models.list()`
    # if this ever 404s again rather than guessing a new default blind.
    groq_model: str = "openai/gpt-oss-120b"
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
    # Sprint 13 (docs/FORECASTING_ENGINE_PLAN.md) — orders sync. One
    # access token/shop domain configured per deployment (the pattern
    # above already established, not new here) means this connector's
    # data belongs to exactly one org; unlike Shopify's own credentials,
    # this has no external gate to wait on — it's just "which of our
    # organizations rows is this pilot's" — but it stays required (no
    # default) rather than silently guessing wrong and mis-attributing
    # a pilot's real sales data to the wrong tenant.
    shopify_organization_id: str = ""

    # Google Trends / Reddit connectors, and the Playwright/httpx web
    # scraper, moved out of this service entirely as of the ingestion-engine
    # split (§12) — see apps/ingestion-engine/. This service no longer holds
    # Reddit credentials or knows how to reach any external source at all;
    # it only reads what that service stages (staged_raw_signals/
    # staged_products, migration 0017) via app/tasks/staged_ingestion.py.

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
    # failures" — also the threshold app/tasks/staged_ingestion.py uses when
    # deciding whether an ingestion-engine source (google_trends/reddit/
    # web_scraping) looks unhealthy, since this app now only ever observes
    # those sources indirectly, through what shows up staged. A documented
    # default, not a spec'd number.
    trend_source_max_consecutive_failures: int = 3


settings = Settings()
