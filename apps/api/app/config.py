from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Runtime connection — RLS-bound app_user role (BR-009). Never the superuser.
    database_url: str = "postgresql+asyncpg://app_user:app_user_local_pw@localhost:5432/trend_intel"
    # Migration-only connection — elevated privileges (CREATE EXTENSION/ROLE, RLS setup).
    database_url_admin: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/trend_intel"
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


settings = Settings()
