from dataclasses import dataclass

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
    # Weekly Google Trends reading per product keyword (app/jobs/market_trend_refresh.py).
    # Providers are tried in this order: DataForSEO ($0.011 a call) then the free,
    # unofficial pytrends, which Google often refuses from our server.
    market_trend_providers: str = "dataforseo,pytrends"
    # Distinct search keywords per client (own products first, then industry market ideas). The
    # name predates counting keywords instead of products; kept so existing .env files still apply.
    market_trend_products_per_org: int = 50
    # Best Sellers chart products' phrases (market_product_phrases) read after the clients' keywords, for their virality ($0.011 each a week).
    market_trend_market_phrases: int = 100
    # A dollar ceiling in calls: 100 x $0.011 = $1.10 a day, $33 a month at the very most, which
    # leaves room inside the $50 DataForSEO budget for the other DataForSEO jobs. Normal use is
    # far lower: each distinct keyword is read about once a week.
    market_trend_daily_dataforseo_calls: int = 100
    market_trend_max_keywords_per_run: int = 400
    market_trend_pytrends_delay_seconds: float = 15.0
    # Weekly keyword dynamics (app/jobs/keyword_dynamics_refresh.py): Google and Amazon secondary keywords per client phrase, with Bing ad
    # clicks. About $0.04 a phrase plus $0.09 per 1,000 keywords for the clicks: 43 phrases is about $1.90 a week. Off unless switched on.
    keyword_dynamics_enabled: bool = False
    keyword_dynamics_max_phrases: int = 60
    # S3 bucket for the raw data archive (app/raw_archive.py). Empty = off.
    raw_archive_bucket: str = ""
    # The one market this server reads search data for (a key of MARKETS below), the same as apps/ingestion-engine's MARKET.
    market: str = "US"


@dataclass(frozen=True)
class Market:
    location_code: int  # DataForSEO's code for the country
    google_geo: str  # Google Trends
    google_hl: str
    bing: bool  # DataForSEO's Bing data has no India (its location list, checked 2026-10-17)


MARKETS = {"US": Market(2840, "US", "en-US", bing=True), "IN": Market(2356, "IN", "en-IN", bing=False)}

settings = Settings()
if settings.market not in MARKETS:
    raise RuntimeError(f"Unknown MARKET {settings.market!r}, valid: {sorted(MARKETS)}")
MARKET = MARKETS[settings.market]
