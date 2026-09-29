from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # A distinct role (migration 0024, apps/api) and — same reasoning as
    # apps/ingestion-engine/app/config.py — a distinct Redis *database
    # index* (2, not api/worker's 0 or ingestion-engine's 1), so this
    # service's Celery app can never collide with either of the others'
    # tasks even though all three point at the same Redis container.
    database_url: str = "postgresql+asyncpg://app_forecasting:app_forecasting_local_pw@localhost:5432/trend_intel"
    redis_url: str = "redis://localhost:6379/2"

    # DataForSEO Clickstream Bulk Search Volume (§4 of the plan doc) — same
    # HTTP Basic Auth login/password pair as
    # apps/ingestion-engine/app/connectors/dataforseo_keywords.py (a
    # separate DataForSEO product from that connector's, but one account's
    # credentials cover every DataForSEO API). Off by default, same
    # reasoning as every other real connector in this codebase: turning
    # this on means the operator has their own DataForSEO account and has
    # accepted the real (small) per-call cost — see §4's cost table.
    dataforseo_connector_enabled: bool = False
    dataforseo_login: str = ""
    dataforseo_password: str = ""
    # A dollar-spend governor, not a free-tier ceiling — same "real money"
    # framing as apps/ingestion-engine's dataforseo_daily_keyword_budget.
    # Default chosen so a full weekly refresh across every category's
    # keyword set (§category_keywords.py, ~25 keywords total) plus a
    # generous margin for per-product keyword sets stays comfortably under
    # the ~$50/month budget the plan doc costed out in §4.
    dataforseo_daily_keyword_budget: int = 2000
    # S3 bucket for the raw data archive (app/raw_archive.py). Empty = off.
    raw_archive_bucket: str = ""


settings = Settings()
