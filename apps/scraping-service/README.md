# Scraping service

Fetches public web pages for **keywords** or **bulk files** of keywords and addresses, through a **rotating proxy pool**, reads the CSS selectors you give it and keeps short values.
One container (FastAPI plus a background worker, SQLite on a volume). It is for `apps/api` to call (Admin → Scraping), not for the internet.

It uses [Scrapling](https://github.com/D4Vinci/Scrapling)'s plain fetcher (`curl_cffi`: a browser's TLS handshake and headers), installed from PyPI at a pinned version.
`apps/scraping-engine/` is a full clone of Scrapling kept for reference only and ignored by git.

Data rules for this service: `docs/DATA_ACQUISITION_TIERS.md` (the 2026-10-12 section).

## Run it

```bash
cp .env.example .env            # set SCRAPING_API_TOKEN, and SCRAPING_PROXIES when you have proxies
cd ../../infra
docker compose --profile scraping up -d --build scraping-engine      # local: http://127.0.0.1:8100
```

`apps/api/.env` needs `SCRAPING_ENGINE_TOKEN` equal to `SCRAPING_API_TOKEN`; the API reaches the service at `http://scraping-engine:8100`.
The profile keeps it out of every existing deploy until you ask for it. On the server it publishes no port.

Tests (no network needed beyond a local test server):

```bash
docker build -t scraping-service-dev . && docker run --rm --user root -v "$PWD:/app" -w /app scraping-service-dev \
  sh -c "pip install -q -r requirements-dev.txt && python -m pytest -q"
```

## The API

Every `/v1` route needs `Authorization: Bearer <SCRAPING_API_TOKEN>`. `GET /health` does not.

| | |
|---|---|
| `POST /v1/jobs` | keywords and/or addresses in JSON, plus what to fetch and keep |
| `POST /v1/jobs/upload` | multipart: `file` (.txt, .csv, .json or .jsonl) and `spec` (the job without keywords) |
| `GET /v1/jobs`, `GET /v1/jobs/{id}` | jobs and their progress |
| `GET /v1/jobs/{id}/results?format=json\|csv` | rows per keyword or address; CSV cells that start with `=`, `+`, `-` or `@` are prefixed with `'` |
| `POST /v1/jobs/{id}/cancel`, `DELETE /v1/jobs/{id}` | queued items are cancelled at once; delete only after cancelling a running job |
| `GET /v1/proxies` | the pool's health, never credentials |

```json
{
  "name": "dog beds",
  "keywords": ["dog bed", "cat toy"],
  "target": {
    "url_template": "https://shop.example/search?q={keyword}",
    "row_selector": ".item",
    "selectors": {"name": "a.name::text", "price": {"css": ".price::text"}, "tags": {"css": ".tag::text", "all": true}},
    "max_rows": 50
  },
  "options": {"use_proxy": true, "delay_seconds": 3, "max_attempts": 3, "timeout_seconds": 30}
}
```

A bulk file holds one keyword or address per line (`.txt`), a `keyword` or `url` column (`.csv`), or a list/`{"keywords": [], "urls": []}` (`.json`, `.jsonl`).
Without a `row_selector` the page is one row; with one, every matching element is a row. Values are whitespace-collapsed and cut to 300 characters.

## Proxies and rotation

`SCRAPING_PROXIES` is a comma- or newline-separated list of `scheme://[user:pass@]host:port` (http, https, socks4, socks5, socks5h), or put them in the file named by `SCRAPING_PROXY_FILE`.

- **Rotation:** round robin (or `SCRAPING_PROXY_STRATEGY=random`). A request that is blocked (403, 429, 503, a bot-check page) rests that proxy **for that site** for `SCRAPING_BLOCKED_COOLDOWN_SECONDS`; one that cannot connect rests **for every site** (60 s, doubling, 15 min at most). The retry leaves from another proxy after a pause; `Retry-After` is honoured up to `SCRAPING_MAX_WAIT_SECONDS`.
- **`SCRAPING_REQUIRE_PROXY=true`** means a request never leaves from this server's own address: with no proxy available the item fails instead.
- **Credentials** are never logged, returned or put in an error message.
- **A pool on AWS:** a few small EC2 instances in different subnets or regions, each running Squid with its own Elastic IP (re-associate an address to change it), listed in `SCRAPING_PROXIES`. Datacenter addresses, AWS included, are the ones large sites block most (our own server is already refused by Google Trends), so watch `blocked` on `/v1/proxies`; a residential proxy provider is the usual fix when it is not enough.

## Paid sources: Walmart and Target through Apify

Walmart and Target draw their products with JavaScript, which a plain fetch cannot read, so a job can name a `source` instead of selectors:

```json
{"keywords": ["candy"], "urls": ["https://www.walmart.com/search?q=dog+bed"], "target": {"source": "walmart", "max_rows": 40}}
```

| `source` | Apify actor | Takes | Columns |
|---|---|---|---|
| `walmart` | `automation-lab/walmart-scraper` | keywords, search addresses (`/search?q=`), product pages (`/ip/`); **not** category pages (`/shop/`) | id, name, brand, price, was_price, savings, on_sale, rating, reviews, seller, flag, in_stock, sponsored, image, product_url |
| `target` | `automly/target-com-scraper` | keywords, search (`/s`), category (`/c/`) and product (`/p/`) pages | id, title, brand, price, regular_price, on_sale, availability, rating, reviews, badges, seller, image, product_url |

One keyword or address is one Apify run. No selectors, row selector or address template with a `source` (422); no proxy and no pause of ours either: Apify does the fetching.

- **Set up:** `SCRAPING_APIFY_TOKEN` (the same Apify account as the ingestion engine's `APIFY_API_TOKEN`). Without it a paid job is refused when it is made.
- **Cost:** about $0.0046 a Walmart product and $0.00155 a Target product, plus about $0.001 and $0.01 a run, counted from the products Apify returned (a pay-per-event run reports 0 in `usageTotalUsd`) at the highest listed tier, so the real bill is at most this. Each item and each job (`cost_usd`) shows it.
- **Walls:** each run has Apify's `maxTotalChargeUsd` (1.5 x the most it could cost); a job stops starting runs once it has spent `SCRAPING_APIFY_MAX_USD_PER_JOB` ($5); no run starts when Apify's monthly usage plus the run plus `SCRAPING_APIFY_BUDGET_RESERVE_USD` ($1) would pass the account's limit; at most `SCRAPING_APIFY_MAX_ITEMS_PER_JOB` (200) keywords and addresses a paid job, `SCRAPING_APIFY_ITEMS_PER_PAGE` (50, at most 100) products each; a run is stopped after `SCRAPING_APIFY_TIMEOUT_SECONDS` (150). Several items run at once, so the spending limit can be passed by the runs already in flight.
- An address must be on the source's own site (`walmart.com`, `target.com`, not a lookalike); one that is not, or a category page Walmart does not support, is a failed item with the reason and costs nothing.
- The token is never put in a result, a message or a log line.

## What it will not do

No logins or cookies, no CAPTCHA solving, no browser of its own (Walmart and Target go through Apify, above). A block is met by resting the proxy and backing off. Pacing is per site: one request at a time, at least `SCRAPING_DOMAIN_DELAY_SECONDS` (2 s) apart; a job can slow it, never speed it.

## Safety

The service fetches whatever address it is given from inside our network, so every address is checked at job creation and again at every fetch (and every redirect): only http and https, port 80 or 443, no credentials in the URL, a host that resolves **only to public addresses** (nothing in 10/8, 172.16/12, 192.168/16, 127/8, 169.254/16, IPv6 loopback or link-local, or an IPv4 address written as IPv6), and, if `SCRAPING_ALLOWED_DOMAINS` is set, only those domains. Known limit: a host that changes its DNS answer between our check and the fetch is not caught here; a proxy does its own lookup and cannot reach our network.
Containers run as a non-root user; `/docs` is off unless `SCRAPING_DOCS=true`.

## Limits and storage

10,000 keywords and addresses a job, 5 MB a file, 200 rows a page. Jobs and results are in SQLite on the `scraping_data` volume (`/data/scraping.db`) and finished jobs are deleted after 30 days. A restart puts items that were running back in the queue. One worker process: `SCRAPING_WORKERS` (4) pages at once across all sites.
