# ingestion-engine

A separate service from `apps/api` — the ingestion-engine split (2026-09).
It has one job: pull raw material from external sources and stage it for
`apps/api` to pick up. It never talks to `apps/api` over HTTP, never
touches anything tenant-scoped, and holds no credentials that app doesn't
also need to know about independently.

## What moved here, and why

- **Google Trends** (`app/connectors/google_trends.py`) — relocated
  verbatim from `apps/api`'s own `app/connectors/`. Same real, working
  fetch logic; only the process boundary and the output destination
  changed (staged tables here, instead of a direct call into `apps/api`'s
  own ingestion pipeline in the same process).
- **DataForSEO Keywords** (`app/connectors/dataforseo_keywords.py`) and
  **Apify social** (`app/connectors/apify_social.py`) — see their
  sections below.

**Removed 2026-10-03** (unused, or unable to work; all recoverable from
git history): Reddit's official API (access was rejected), Etsy, eBay (no developer
account), YouTube's Data API, Keyword Planner (DataForSEO sells the same
data), Slack, and Apify's Facebook and Snapchat platforms. What stays is
what gets us free or cheap e-commerce data: Google Trends, DataForSEO, the news feeds, Amazon snapshots and reviews
and Apify's keyword-search platforms.

## Amazon reviews (2026-10-08)

`collect_amazon_reviews` (daily 05:30 UTC, `app/connectors/amazon_reviews.py`) reads 40 recent reviews of the best-selling listing of each client phrase
(Apify `junglee/amazon-reviews-scraper`, $0.005 a review, a phrase about once a month) into `amazon_review_samples`. The API worker counts them into "what
buyers say" on the Discover page and deletes the text (`docs/SENTIMENT_PLAN.md`). Settings: `AMAZON_REVIEWS_ENABLED` (default true), `AMAZON_REVIEWS_PER_PHRASE`,
`AMAZON_REVIEWS_REFRESH_DAYS`, `AMAZON_REVIEWS_MAX_PHRASES_PER_RUN`, `AMAZON_REVIEWS_DAILY_BUDGET`, `AMAZON_REVIEWS_MIN_LISTING_REVIEWS`,
`AMAZON_REVIEWS_TIMEOUT_SECONDS`. **It buys nothing until an admin turns on the `amazon_reviews` switch in Admin -> Sources** (migration 0064 seeds it OFF).

## Firecrawl stores (2026-10-25)

`collect_store_catalogs` (daily 03:00 UTC, `app/connectors/store_catalog.py`, client `app/connectors/firecrawl.py`) reads the approved
competitor stores (Admin → Stores, migration 0091) through Firecrawl Cloud, each about weekly: robots.txt first, then a Shopify store's
`/products.json` 250 products a page (1 credit a page), or any other store's product pages from its site map (1 credit a page), at most
`FIRECRAWL_MAX_PAGES_PER_DOMAIN` pages a store (a bigger catalogue is read up to the cap: the 2026-10-26 live check found gymshark.com
with 7,000+ products, 29+ pages), prices from JSON-LD or OpenGraph. One snapshot row per product per day. A product new at a store becomes one `firecrawl_store`
signal, but only when that read and the store's previous one each saw the whole catalogue (`catalogue_complete`: not capped,
nothing refused or lost): a page missing from a sample is not a new product. Pages of one store are read one at a time, `FIRECRAWL_PAGE_GAP_SECONDS`
apart; a store that blocks three times is dropped until an admin unblocks it.

Settings (all off or zero by default, so nothing is spent until set): `FIRECRAWL_CONNECTOR_ENABLED`, `FIRECRAWL_API_KEY`,
`FIRECRAWL_CREDITS_PER_DAY` (Hobby: 150), `FIRECRAWL_CREDITS_PER_MONTH` (Hobby: 4500), `FIRECRAWL_CREDIT_RESERVE` (500: stop when the
account has fewer left), `FIRECRAWL_MAX_DOMAINS_PER_RUN` (Hobby: 10), `FIRECRAWL_MAX_PAGES_PER_DOMAIN` (100), `FIRECRAWL_REFRESH_DAYS` (6),
`FIRECRAWL_MAX_CONSECUTIVE_FAILURES` (3), `FIRECRAWL_PAGE_GAP_SECONDS` (2), `FIRECRAWL_TIMEOUT_SECONDS` (45),
`FIRECRAWL_STEALTH_CREDITS_PER_PAGE` (5, claimed per page of a store allowed the anti-bot proxy; the real charge is settled after each call).
**It also needs the `firecrawl` switch and the `firecrawl_store` source turned on in Admin** (both seeded OFF). A store too big for what
is left of a budget keeps a cursor and finishes on the next run. The real `creditsUsed` of every call is logged per store in the job's
result (Admin → Monitoring) and summed per store on Admin → Stores.

### Phase 3 settings (2026-10-26)

- `FIRECRAWL_GENERIC_REFRESH_DAYS` (14): a generic store costs a credit per product page, so it is read half as often as a Shopify store
  (`FIRECRAWL_REFRESH_DAYS`, 6).
- `FIRECRAWL_MAX_PARALLEL_DOMAINS` (1): stores read at once. Each store is still read one request at a time, its pages the gap apart, so
  throughput comes from more stores, never a faster one. Hobby allows 5 requests at a time.
- AI extraction for a store whose pages carry no JSON-LD or OpenGraph price: an admin turns it on per store (Admin -> Stores, `use_llm`,
  migration 0093) and `FIRECRAWL_LLM_PAGES_PER_DAY` (0, off) caps the pages a day. Such a store's pages are read only by Firecrawl's JSON
  format (`FIRECRAWL_LLM_CREDITS_PER_PAGE`, 5, Firecrawl's billing page; measured 5 a page on crutchfield.com), never scraped first. While
  the cap is 0 the store waits without any call.
- Batch scrape and `FIRECRAWL_POLL_SECONDS` are not used: single scrapes keep one store's pages provably 2 s apart (see the phase 0 report).

## Flipkart listings (India, 2026-10-28)

`collect_flipkart_listings` (daily 04:15 UTC, `app/connectors/flipkart.py`) reads the category pages in `FLIPKART_CATEGORIES_JSON` (the owner's
India categories: kurtis, sarees, men's t-shirts, home décor, beauty and grooming, makeup) about weekly (`FLIPKART_REFRESH_DAYS`, 6), into
`marketplace_listing_snapshots` (`source='collector'`). It is free: our own plain fetch, a normal browser User-Agent, robots.txt read every run
(category and product pages allowed, search forbidden), one request every `FLIPKART_PAGE_GAP_SECONDS` (2 s). Products come from the page's own
state JSON (`window.__INITIAL_STATE__`): rank, title, brand, price, MRP, rating, rating count, stock, link, image; sponsored cards are labelled.
Flipkart varies what a card carries between requests (live 2026-10-28: two price shapes, and fashion cards sometimes without ratings or stock):
both price shapes are read, and a page with no ratings or stock on any card is read once more and the richer copy kept. A refused page is tried
once through Firecrawl when `FIRECRAWL_API_KEY` is set (`FLIPKART_FIRECRAWL_FALLBACK`). Off unless `FLIPKART_COLLECTOR_ENABLED`, `MARKET=IN` and
the Admin switch `flipkart` (seeded OFF, migration 0095). First live run: 6 categories, 237 products, $0.

## The product scraper's feed (2026-11-02)

`collect_scrape_feed` (daily 11:00 UTC, `app/connectors/scrape_feed.py`) reads the days the product scraper (repo
`suryarott/product-scraper`, its `docs/FEED_SCHEMA.md`) published to `s3://<bucket>/scrape/<source>/dt=<day>/`, the last
`SCRAPE_FEED_LOOKBACK_DAYS` (3) days, each only once its `_SUCCESS` exists and each part only when its sha256 matches the manifest.
YouTube and Pinterest rows and the daily signals (price drops, rank climbs, new on chart, ...) go to `staged_raw_signals` as
`scrape_<source>`; Amazon chart entries go to `marketplace_listing_snapshots` (`source = 'scraper'`); product-crawl rows stay in S3.
Re-reading a day adds nothing. Each server reads its own market's rows (the record's `market`, `us` or `in`; older rows are `us`).
Its stops: `SCRAPE_FEED_ENABLED`, the Admin switch `scrape_feed` (seeded OFF,
migration 0096) and each source's Admin -> Sources row. Reading S3 needs the app role's `scrape-feed-read` policy
(`infra/terraform/s3.tf`); `SCRAPE_FEED_DIR` reads a local copy instead (local compose). Free: our own bucket.

## The web scraper was removed (2026-10-08)

The generic scraper (`app/scraping/`: httpx first, Playwright for pages that need JavaScript, a "Router Agent" that chose between them, JSON-LD
product extraction and `trafilatura` article text) was off since 2026-10-06, pointed only at two `books.toscrape.com` practice pages, and
its product output (`staged_products`) was never read by anything but an admin table. The code, the `playwright` and `trafilatura` dependencies,
the Playwright base image (3.5 GB; the engine image is now a plain Python 3.12 slim image, 0.6 GB), its Admin → Sources row and its task are gone;
all of it is in git history (the commit before "Remove the web scraper"). The `staged_products` table is left in the database, unread.

## Why a separate service at all

The collectors hold the third-party credentials (Apify, DataForSEO) and write only into staging tables through a role that can do nothing else.
Keeping them out of `apps/api` means a vendor hiccup or a slow pull never shares a process, a Redis database or a database role with the app that
serves clients.

## The hand-off

Writes to `staged_raw_signals` in the same Postgres apps/api uses (migration `0017_ingestion_engine`, in `apps/api`), plus the snapshot tables of
later migrations (hashtag counters, news, Amazon snapshots, the Amazon reviews queue), through the `app_ingestion` role, which can `SELECT`/`INSERT` on those and
nothing else in the schema. `apps/api`'s own
`app/tasks/staged_ingestion.py` reads and clears (marks `processed_at`
on) what's there every 30 minutes, on its existing ingestion cadence.

## Running it

Same Redis container as `apps/api`, but a **different database index**
(`REDIS_URL=redis://redis:6379/1` vs. `apps/api`'s `.../0`) — full broker
isolation with no queue-name juggling; this service's worker can never
pick up `apps/api`'s tasks or vice versa.

```bash
docker compose up -d ingestion-engine ingestion-engine-beat
```

## Turning sources on

Nothing here runs against a real external source until you say so —
same "off by default, a deliberate operator decision" pattern as
`apps/api` has always used for these. Each source also needs its toggle
switched on in Admin → Sources (every source starts disabled there), and
a collector that is switched on but can't run (missing credentials, or
every request failing) shows up as a failed job in Admin → Monitoring.

- **Google Trends**: `GOOGLE_TRENDS_CONNECTOR_ENABLED=true`. No account
  needed; accepting `pytrends`' ToS exposure at whatever volume you run
  it at is the actual decision.
- **DataForSEO Keywords**: pay-as-you-go account at
  [app.dataforseo.com](https://app.dataforseo.com), then
  `DATAFORSEO_CONNECTOR_ENABLED=true`, `DATAFORSEO_LOGIN`,
  `DATAFORSEO_PASSWORD` from the API Access tab (distinct from your
  account login). Real (small) dollar cost per call, not a free quota —
  see `dataforseo_keywords.py`'s own docstring. It searches the keywords
  of the active query sets (`INGESTION_QUERY_CATEGORIES`, default
  `generic`: six keywords, about $0.09 a run).
- **Apify social** (Reddit, Instagram, TikTok, X, YouTube, Pinterest,
  Threads; production runs only `APIFY_PLATFORMS=instagram,tiktok,youtube`, on the clients' own phrases, checked 2026-10-25):
  see "Apify social setup" below — read it before flipping this
  on, it's a materially different risk category from every connector
  above it.

## Apify social setup

Read this before enabling `APIFY_CONNECTOR_ENABLED` — it's not the same
kind of decision as any connector above it.

Every other source in this file is an official, sanctioned API or a
licensed data vendor (Tier 1). This one pays a third party (Apify) to scrape each platform's
logged-out pages on our behalf and resells the result as an API call —
the exact risk category this codebase removed `amazon.py`/`tiktok.py`
over on 2026-09-09 (see `docs/DATA_ACQUISITION_TIERS.md`). It exists
because most official social APIs are unavailable to this project, and
the user explicitly chose to proceed after that precedent was explained.

1. **Create an Apify account** at [apify.com](https://apify.com) — free
   tier includes $5/month usage credit, no card required.
2. **Get an API token** from
   [console.apify.com/settings/integrations](https://console.apify.com/settings/integrations).
3. Set `APIFY_CONNECTOR_ENABLED=true` and `APIFY_API_TOKEN=...`.
4. **Enable each source in Admin → Sources** (`apify_instagram`,
   `apify_tiktok`, …). Required: the engine checks the admin toggle
   before every pull and skips (and doesn't pay for) any platform that
   is disabled there (`RESPECT_ADMIN_SOURCE_TOGGLE`, default true).

Each stored item carries its evidence (migration 0037): post URL,
`published_at`, the query/hashtag/subreddit that found it, separate
metrics (likes, comments, shares, views…), the Actor and run id, and the
query-set version. Items published more than `APIFY_MAX_ITEM_AGE_DAYS`
(default 30) ago are dropped — "top" searches return years-old posts.
What gets searched comes from versioned query sets in `app/query_sets.py`,
selected with `INGESTION_QUERY_CATEGORIES` (default `generic`, the
original six seeds).

| Platform | Actor | Mode | ~$/1,000 results |
|---|---|---|---|
| Reddit | `trudax/reddit-scraper-lite` | subreddits from the active query sets | 3.40 |
| Instagram | `apify/instagram-hashtag-scraper` | hashtags derived from the active query sets | 1.90–2.60 |
| TikTok | `clockworks/tiktok-scraper` | keyword search | 1.70 |
| X | `apidojo/tweet-scraper` | keyword search, 50-tweet minimum per run | 0.40 |
| YouTube | `streamers/youtube-scraper` | keyword search | 2.40 |
| Pinterest | `bovi/pinterest-scraper` | keyword search | 2.80–5.00 |
| Threads | `themineworks/threads-scraper` | keyword search, one query per run | 2.00 |

Every Actor was verified logged-out and pay-per-result (no monthly
rental) against its own Store page before building. Things worth knowing:

- **Facebook and Snapchat were removed 2026-10-03**: neither Actor
  supports keyword search logged-out, so they could only monitor fixed
  pages and usernames, not discover trends.
- **Pinterest's Actor is thinly used** — the only well-rated one is a
  $35/month rental. Swap if it proves unreliable (its parser in
  `apify_social.py` is coupled to its output schema).
- **X needs a paid Apify plan in practice**: free users get 5 runs/month
  of 10 items, against the Actor's own 50-tweet minimum.
- **Cost**: `APIFY_MAX_ITEMS_PER_PLATFORM` (50) × 7 platforms,
  once/day, is roughly $25/month worst case — beyond the $5 free credit.
  `APIFY_DAILY_ITEM_BUDGET` (500) caps items *requested* per day across
  all platforms, before any run starts. Each finished run's real cost
  (Apify's `usageTotalUsd`) is also logged per platform and in total on
  every task run, the same way `dataforseo_keywords.py` logs its spend.
  Small runs cost more per item than the headline rates (per-run start
  fees): the first live run's 10-item Reddit pull cost $0.08, not $0.034.
  Trim `APIFY_PLATFORMS` to run fewer.
- **Free plan and X**: free users get 5 X runs/month capped at 10 items,
  so the daily schedule exhausts that within a week. Drop `x` from
  `APIFY_PLATFORMS` on the free plan, or upgrade.

**Live-verified 2026-09-26** against a real free-plan account: 7 of 8
seeded platforms returned real data on the first run, which also caught
four real gaps, all since fixed — a (since removed) Facebook run succeeded but the single
long-held HTTP call dropped before returning it (runs are now started,
polled, then read, so a dropped connection just retries); Reddit's vote
and comment counts only exist with `includeMediaLinks`, and without its
`skip*` flags most paid items were community/comment records; Pinterest's
`maxItems` turned out to be per keyword; and Pinterest search returns no
repin counts, now stored as NULL engagement rather than a misleading 0.

## Budgets

`app/quota.py` is a Redis-backed counter, keyed per source per calendar
day (or month), that a connector checks *before* spending a call. Once the
budget is claimed the connector stops and says so in its task result,
rather than erroring. It currently guards DataForSEO's daily keyword
budget (`DATAFORSEO_DAILY_KEYWORD_BUDGET`, default 500) and Firecrawl's day
and month credit budgets (claimed per call, the unspent part given back
with `release()`).

The shipped beat schedule (`app/celery_app.py`): Google Trends every 6
hours (Google refuses rapid repeat requests from a cloud address),
DataForSEO every 6 hours and Apify once a day each (monthly
search volumes don't shift hour to hour, and Apify is pay-per-result).


