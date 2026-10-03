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
- **Web scraping** (`app/scraping/`) — new. Two-tier fetch (`httpx` first,
  Playwright for targets that declare or get classified `needs_js`), then
  either a structured product extraction (`app/scraping/products.py` —
  JSON-LD for real e-commerce sites, or a named per-site parser) or, for
  anything that isn't a product listing, `trafilatura`-based article-text
  cleaning. Used to be a three-tier fetch with a Botasaurus-driven
  anti-detect tier for bot-walled targets — removed 2026-09-09, see "The
  Router Agent" below for what a bot-walled target does instead now.
- **eBay** (`app/connectors/ebay.py`) — the official Browse API
  (OAuth2 `client_credentials`): free, real marketplace listings and
  prices, and not a vendor scraping a platform on our behalf. It replaced
  the omkarcloud-hosted Amazon/TikTok connectors (removed 2026-09-09, same
  day as Botasaurus; see `docs/DATA_ACQUISITION_TIERS.md` at the repo
  root). See "Turning sources on" below for setup.
- **DataForSEO Keywords** (`app/connectors/dataforseo_keywords.py`) and
  **Apify social** (`app/connectors/apify_social.py`) — see their
  sections below.

**Removed 2026-10-03** (unused, or unable to work; all recoverable from
git history): Reddit's official API (access was rejected), Etsy, YouTube's
Data API, Keyword Planner (DataForSEO sells the same data), Slack, and
Apify's Facebook and Snapchat platforms. What stays is what gets us free
or cheap e-commerce data: Google Trends, eBay, the web scraper,
DataForSEO, and Apify's keyword-search platforms.

## Bot-walled targets: no anti-detect tier any more

Until 2026-09-09 a target sitting behind real bot-detection (Cloudflare,
Datadome, PerimeterX — not just "needs JavaScript rendered") routed to
[Botasaurus](https://github.com/omkarcloud/botasaurus)
(`app/scraping/antibot.py`), which drove a real Chrome over the DevTools
Protocol to clear it. Removed: carrying a real Chrome binary and
Botasaurus's own dependency chain (seven sub-packages) for one fetch tier
was more than this service wants to own, on top of the omkarcloud
vendor-API removal the same day (see `docs/DATA_ACQUISITION_TIERS.md`).

A bot-walled target now has nowhere to route — the Router Agent still
detects it (same heuristic as before), but raises
`router.UnsupportedTargetError` and the target is skipped, surfaced in
the task result's `failed_targets` the same as any other per-target
failure, rather than guessing with plain Playwright against a wall that
already said no.

## The Router Agent

Leave `needs_js` unset on a `ScrapeTarget` (the default for a target you
add without specifying it) and `app/scraping/router.py` decides for you,
per target, the first time it's fetched in a given worker process: a
cheap plain `httpx` probe first, then

- a 403/429/503 status or a literal challenge-page marker (Cloudflare,
  Datadome, PerimeterX, Distil/Imperva, Incapsula) → unsupported, skipped
  (see above)
- otherwise, too little real visible text once `<script>`/`<style>`
  content and tags are stripped out (a JS-mounted shell, not a thin real
  page — calibrated against a real "needs JS" demo page vs. real
  `books.toscrape.com` listing pages while building this) → `needs_js`
- otherwise, plain `httpx`

Setting `needs_js` explicitly on a target opts it out of this entirely —
the router only ever runs for a target the operator hasn't already made
a call on (see `router.py`'s own docstring). The decision is cached in
memory for that worker process's lifetime, not persisted across
restarts — a real Target Registry (a DB table instead of
`SCRAPE_TARGETS_JSON`) is the natural home for a durable version of this,
and is called out as the next step in
[docs/INGESTION_AGENTIC_ARCHITECTURE.md](../../docs/INGESTION_AGENTIC_ARCHITECTURE.md).
Not yet implemented: a robots.txt check (that doc's FR2) — this router is
the fetch-tier heuristic only.

## Why a separate service at all

Playwright needs a real headless-browser runtime — hundreds of MB of
Chromium plus OS-level shared libraries. Bundling that into `apps/api`'s
image (or `worker`'s) would repeat a real problem this codebase already
hit once: one new dependency ballooning a shared image and multi-hour
rebuild times for everyone (see `apps/api/Dockerfile`'s own comments on
the torch/CUDA incident). Isolating it here means only this one image
carries that weight.

## The hand-off

Writes to two tables in the same Postgres apps/api uses — `staged_raw_signals`
and `staged_products` (migration `0017_ingestion_engine`, in `apps/api`)
— through the `app_ingestion` role, which can `SELECT`/`INSERT` on exactly
those two tables and nothing else in the schema. `apps/api`'s own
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
- **Web scraping**: on by default (`SCRAPE_CONNECTOR_ENABLED=true`),
  pointed at two `books.toscrape.com` category pages — a real site built
  specifically for scraping practice (no `robots.txt`, "We love being
  scraped!" on every page), not a production target. Add real targets via
  `SCRAPE_TARGETS_JSON` — each URL you add is your own robots.txt/ToS
  decision. The two shipped targets pin `"needs_js": false` explicitly;
  omit it on a target you add to let the Router Agent (see above) decide.
- **eBay**: register a free app at
  [developer.ebay.com/my/keys](https://developer.ebay.com/my/keys)
  (instant, no approval wait) for an "App ID"/"Cert ID" pair, then
  `EBAY_CONNECTOR_ENABLED=true`, `EBAY_CLIENT_ID=...`, `EBAY_CLIENT_SECRET=...`.
- **DataForSEO Keywords**: pay-as-you-go account at
  [app.dataforseo.com](https://app.dataforseo.com), then
  `DATAFORSEO_CONNECTOR_ENABLED=true`, `DATAFORSEO_LOGIN`,
  `DATAFORSEO_PASSWORD` from the API Access tab (distinct from your
  account login). Real (small) dollar cost per call, not a free quota —
  see `dataforseo_keywords.py`'s own docstring. It searches the keywords
  of the active query sets (`INGESTION_QUERY_CATEGORIES`, default
  `generic`: six keywords, about $0.09 a run).
- **Apify social** (Reddit, Instagram, TikTok, X, YouTube, Pinterest,
  Threads): see "Apify social setup" below — read it before flipping this
  on, it's a materially different risk category from every connector
  above it.

## Apify social setup

Read this before enabling `APIFY_CONNECTOR_ENABLED` — it's not the same
kind of decision as any connector above it.

Every other source in this file is either an official, sanctioned API
(Tier 1) or this service's own direct scrape of a page with no
robots.txt/anti-scraping stance (`web_scraping`, Tier 2 but *our own*
scrape). This one pays a third party (Apify) to scrape each platform's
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
budget (`DATAFORSEO_DAILY_KEYWORD_BUDGET`, default 500). eBay's Browse API
is quota'd by eBay at a number far above this service's handful of calls a
day, so `ebay.py` has no guard of its own.

The shipped beat schedule (`app/celery_app.py`): Google Trends every 30
minutes, the scraper every 2 hours, eBay, DataForSEO and Apify once a day
each (marketplace listings and monthly search volumes don't shift hour to
hour, and Apify is pay-per-result).

**Known gap, not introduced here**: eBay's results land in
`staged_products` the same way a scraped product-listing page's do, but
nothing on `apps/api`'s side yet promotes `staged_products` rows into the
real product catalog or trend/product mapping — they're visible on
`/admin/ingestion` (staged, recent) and nothing further. Pre-existing gap
from the `web_scraping` connector; `ebay.py` is just a producer hitting
the same dead end.

