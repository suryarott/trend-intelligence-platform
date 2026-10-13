"""Settings of the scraping service. Everything is an environment variable with the prefix SCRAPING_ (or a line in .env)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SCRAPING_", env_file=".env", extra="ignore")

    # The caller (apps/api) sends it as "Authorization: Bearer <token>". Until one is set the service answers 503 to every request except /health.
    api_token: str = ""
    docs: bool = False  # /docs and /openapi.json list every route: off unless asked for

    db_path: str = "/data/scraping.db"  # jobs and results (SQLite, on a volume)
    result_ttl_days: int = 30  # finished jobs older than this are deleted at start-up

    # Proxies: comma- or newline-separated URLs (http, https, socks5, socks5h, socks4), with credentials if the provider needs them
    # ("http://user:pass@host:3128"), or a file with one per line. Never logged or returned with credentials.
    proxies: str = ""
    proxy_file: str = ""
    proxy_strategy: str = "round_robin"  # or "random"
    # True: a fetch never leaves from this server's own address; with no proxy available the item fails instead.
    require_proxy: bool = False
    blocked_cooldown_seconds: int = 300  # a proxy that was blocked by a site rests that long for that site
    proxy_fail_cooldown_seconds: int = 60  # a proxy that could not connect rests this long, doubling with each failure in a row

    # Politeness and limits
    workers: int = 4  # pages fetched at once, across all sites; one at a time per site
    domain_delay_seconds: float = 2.0  # least gap between two requests to the same site (a job can ask for more, not less)
    max_attempts: int = 3
    timeout_seconds: int = 30
    max_wait_seconds: int = 60  # the longest pause for a Retry-After or a resting proxy
    impersonate: str = "chrome"  # the browser whose TLS and headers the plain fetcher copies

    max_items_per_job: int = 10_000
    max_upload_bytes: int = 5_000_000
    max_rows_per_page: int = 200
    max_value_chars: int = 300  # a value kept from a page is a short snippet, never the page's text

    # Paid sources (app/apify.py): Walmart and Target through Apify actors, billed per product, for the sites that need a browser.
    apify_token: str = ""  # without it a paid source is refused when the job is made
    apify_base_url: str = "https://api.apify.com/v2"
    apify_timeout_seconds: int = 150  # one run, then it is aborted
    apify_items_per_page: int = 50  # products read for each keyword or address unless the job says fewer (Walmart gives about 40 a page)
    apify_max_items_per_page: int = 100
    apify_max_items_per_job: int = 200  # keywords and addresses in one paid job
    apify_max_usd_per_job: float = 5.0  # a job stops starting runs once it has spent this much
    apify_budget_reserve_usd: float = 1.0  # runs stop when Apify's monthly usage is this close to the account's limit

    # Which hosts may be fetched: any public one when empty, otherwise these domains (and their subdomains).
    allowed_domains: str = ""
    allow_private_hosts: bool = False  # tests only: lets the service fetch localhost


settings = Settings()
