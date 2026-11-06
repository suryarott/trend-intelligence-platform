# What we save from every outside call, and where

Two places hold data from the APIs we call:

- **S3 bucket `nexsys-pilot-raw-875699231251`** (the "raw archive"): what each call returned or sent,
  untouched, one gzipped JSON object per call. This is the full record. Nothing here is ever changed,
  and the app can only add objects (no reads or deletes), so it cannot lose or alter history. Objects
  are named `<kind>/<source>/dt=<date>/<time>-<id>.json.gz`; each holds `{source, fetched_at, ...details, data}`.
- **The RDS database**: the useful, boiled-down result (signals, scores, matches) the product runs on.
  Signals are kept for a limited time; S3 is the permanent copy.

Secrets are never saved: API keys, passwords and OAuth tokens travel in request headers, which are not
part of what is archived, and the Shopify token exchange is deliberately not archived at all.

Updated 2026-10-04 (audit: only some calls were saved; now every data call is, see "Not saved" at the end). Checked 2026-10-25: the bucket also holds `api/dataforseo_amazon/`, `api/dataforseo_keyword_dynamics/`, `api/dataforseo_keyword_suggestions/` and `api/dataforseo_keyword_suggestions_audit/`, not listed per source below.

## Per source

| Outside service | What we call it for | S3 (full record) | Database (what the product uses) |
|---|---|---|---|
| **DataForSEO keywords** | Search volume for trend keywords (collector, every 6 hours) | `api/dataforseo_keywords/` the full answer; `staged-signals/dataforseo_keywords/` the rows we kept | `staged_raw_signals` then `raw_signals` |
| **DataForSEO Google Trends** | Daily collector (ingestion), weekly market-trend score (forecasting), Market Research screen (api) | `ingestion/`, `forecasting/` and `api/` `dataforseo_trends/`, **refusals and errors included** | `raw_signals`; `keyword_market_trends`; `research_reports` |
| **DataForSEO clickstream** | Search volume per product and category keyword (weekly, forecasting) | `api/dataforseo_clickstream_bulk/` | `keyword_search_volume` |
| **DataForSEO historical search volume** | Seasonal outlook per search keyword: 94 months of history read once a month (forecasting, 16th), and on a client's upload | `api/dataforseo_historical_search_volume/` (the whole response, so the monthly series is kept here only) | `keyword_seasonal_outlook`: derived numbers only (signal, the change in the same stretch last year and the year before), never the monthly series |
| **DataForSEO Google Shopping** | Matching a product, competitor prices | `api/dataforseo_merchant_products/` and `_product_info/` the result; `..._post/` the posted task with its id and **cost**; `api/dataforseo_merchant_error/` refused requests | `product_enrichments`; `merchant_search_prices` (price cache) |
| **Google Trends via pytrends** (free route) | Backup for the two Trends jobs | `ingestion/pytrends/` and `forecasting/pytrends/` the rows Google returned; **refused attempts recorded too**; `staged-signals/google_trends/` the signals derived | `raw_signals`; `keyword_market_trends` |
| **Apify** (Reddit, Instagram, TikTok, X, YouTube, Pinterest, Threads) | Social trend signals | `staged-signals/apify_<platform>/` the rows we kept (a ~200-character snippet each, by policy) | `staged_raw_signals` then `raw_signals` |
| **Apify Amazon reviews** (buyer sentiment, off until an admin switches it on) | What buyers say about a kind of product | **Nothing in S3 on purpose** (rules 2 and 5: no full third-party text). The review text waits in `amazon_review_samples` until the API worker has counted it (at most 3 days), then is deleted | `phrase_sentiment` (counts, average stars, up to 3 praise and 3 complaint phrases) |
| **Apify Amazon Best Sellers** (on: `AMAZON_BESTSELLERS_ENABLED=true` since before 2026-10-25) | What sells across the market, per Amazon department | `api/apify_amazon_bestsellers/` the whole response of each chart read, empty or failed runs too | `amazon_bestseller_snapshots` (rank, ASIN, title, price, rating, reviews per chart per day) |
| **Scraping service** (moved to its own repository on 2026-10-15; no longer part of this deployment) | Pages fetched for keywords and bulk files by an admin | **Nothing in S3 on purpose** (rules 2 and 5: it keeps short values only, at most 300 characters each, never a page's text). Jobs and their rows live in SQLite on the `scraping_data` volume (`/data/scraping.db`), deleted 30 days after a job finishes; the API keeps only an audit entry per job (`audit_logs`, hosts and counts) | the volume, not RDS |
| **Competitor stores** (read by the product scraper since 2026-11-06, Firecrawl only as its paid fallback; off until switched on) | Approved competitor stores' public catalogues, about weekly each | `output/stores/` the approved list the API publishes for the scraper (`latest_<market>.json`, a dated copy a day); `scrape/stores/` the scraper's parsed product rows of each store read and each read's outcome (**not** the HTML, rules 2 and 5; `api/firecrawl_store/` holds the engine's reads before the move); `staged-signals/firecrawl_store/` the "New at" signals | `competitor_product_snapshots` (one row per product per day: price, compare-at, currency, stock, rating, title ≤300 characters); `collector_scrape_targets` (the stores and what each read learned); Firecrawl credits per store per day in the `collect_scrape_feed` job's `result_json` (`stores`), and in the scraper's own `firecrawl_spend` table. Read by the API for the Pricing card, Product Detail, price events and stock lookups: a listing an approved store sells is answered from these rows (`competitor_stock_checks.source = 'firecrawl'`, no DataForSEO call) |
| **Firecrawl retention** (rule, 2026-10-26) | `competitor_product_snapshots` measured at ~1.1 KB a row with indexes (10,663 rows, 11 MB). At full Hobby use (~31,000 product rows a week) that is ~34 MB a week, ~1.8 GB a year (estimate) on a 20 GB database that autoscales to 100 GB | S3 `api/firecrawl_store/` keeps every read's parsed rows | Keep every row for 12 months, then one row per product per month. No pruning job and no change detection yet (rows are already weekly, generic stores fortnightly): build them when the table passes 2 GB |
| **Product scraper feed** (our own scraper on a Hetzner server, repo `product-scraper`; read daily by the ingestion engine, off until switched on) | Amazon New Releases charts, this week's YouTube uploads per keyword, Pinterest's top trending searches, the team's product listing pages, and the daily early-signal file | `scrape/<source>/dt=<day>/`: `part-0000.jsonl.gz` (parsed rows, never HTML; social text ≤ 200 characters), `manifest.json`, `_SUCCESS`; `scrape/signals/`; the old `scrape/crawl4ai/` CSV/JSON exports; the scraper writes here with its own put-only IAM user, the app role may only read `scrape/*` | `staged_raw_signals` then `raw_signals` (`scrape_*` sources: YouTube, Pinterest, signals); `marketplace_listing_snapshots` (`source = 'scraper'`, Amazon chart entries) |
| **Publisher RSS feeds** (News page) | E-commerce news | `staged-news/news_rss/` | `news_articles` |
| **AI models** (Gemini, OpenRouter backup, Ollama; the Anthropic client was removed 2026-10-08) | Categorising, naming trends, attributes, explanations | **`api/llm_<provider>/` every call: prompt, answer or error, model, time taken** (new) | The results: product `attributes`, trend names, explanations |
| **Shopify** (client orders) | Sales history for forecasting | **`api/shopify_orders/` every page of orders** (new). The query asks only for order id, date, SKU, quantity, price and discount: no customer details exist in it | `sales_history` |

## Where to look

- Browse in the AWS console (S3, the bucket above) or with the CLI, for example one day of Gemini calls:
  `aws s3 ls s3://nexsys-pilot-raw-875699231251/api/llm_gemini/dt=2026-10-05/`
- Open one: `aws s3 cp s3://.../<key> - | gunzip`.
- Retention: kept forever. Objects over 128 KB move to cheaper storage after 90 days (infra/terraform/s3.tf).
  At the current volume this costs cents a month.
- Archiving is switched on by `RAW_ARCHIVE_BUCKET`; empty means off (local development and tests).
  If S3 is unreachable the call still succeeds and the database still gets its rows; only that archive copy
  is lost (a log line says `raw archive failed`).

## Not saved, and why

| Call | Why not |
|---|---|
| **Raw Apify output and raw scraped pages** (full post text, HTML) | The project's own rules (`docs/DATA_ACQUISITION_TIERS.md`, rules 2 and 5: factual extraction only, "don't store raw scraped text beyond a short snippet") are the legal footing for scraping. We keep the snippet rows. Saving the full text would break that rule. **Your decision**, see below. |
| Shopify OAuth sign-in (token exchange and refresh) | The answers are access tokens |
| Clerk sign-in checks | Authentication traffic, no data |
| Emails sent (Resend) and alert webhooks sent to clients | They are outbound messages, not data pulled |
| "Still waiting" polls of a DataForSEO task | Only the finished or failed answer matters; every minute's poll would be thousands of empty objects |

## Cost and volume

One S3 write costs about 0.5 cents per 1,000. Today's volume is a few thousand objects a day at most
(each LLM call is one small object), so well under a dollar a month.
