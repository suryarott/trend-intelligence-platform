# ingestion-engine

A separate service from `apps/api` — the ingestion-engine split (2026-09).
It has one job: pull raw material from external sources and stage it for
`apps/api` to pick up. It never talks to `apps/api` over HTTP, never
touches anything tenant-scoped, and holds no credentials that app doesn't
also need to know about independently.

## What moved here, and why

- **Google Trends** (`app/connectors/google_trends.py`) and **Reddit**
  (`app/connectors/reddit.py`) — relocated verbatim from `apps/api`'s own
  `app/connectors/`. Same real, working fetch logic; only the process
  boundary and the output destination changed (staged tables here,
  instead of a direct call into `apps/api`'s own ingestion pipeline in
  the same process).
- **Web scraping** (`app/scraping/`) — new. Three-tier fetch (`httpx`
  first, Playwright for targets that declare `needs_js`, Botasaurus
  (`app/scraping/antibot.py`) for targets that declare `needs_antibot` —
  see below), then either a structured product extraction
  (`app/scraping/products.py` — JSON-LD for real e-commerce sites, or a
  named per-site parser) or, for anything that isn't a product listing,
  `trafilatura`-based article-text cleaning.
- **Amazon** (`app/connectors/amazon.py`) and **TikTok**
  (`app/connectors/tiktok.py`) — new. Neither is a scrape this service
  runs itself: both call a hosted, free-tier REST API from
  [omkarcloud](https://github.com/omkarcloud) (the same org behind
  Botasaurus above) — real marketplace search results and a real
  trending-videos feed, respectively, without either platform's own
  anti-bot defenses being this service's problem to solve. See "Hosted-API
  sources" below for setup and their (small) free-tier budgets.
- **YouTube** (`app/connectors/youtube.py`) — new. Unlike Amazon/TikTok
  above, this calls the *official* YouTube Data API v3 directly — no
  vendor scraping the platform on our behalf. See "Turning sources on"
  below, and [docs/DATA_ACQUISITION_TIERS.md](../../docs/DATA_ACQUISITION_TIERS.md)
  at the repo root for why that distinction (Tier 1 vs. vendor-mediated
  Tier 2) matters and how every source here is actually classified.
- **Keyword Planner** (`app/connectors/keyword_planner.py`) — new. The
  official Google Ads API's `KeywordPlanIdeaService` — real search-volume
  and month-by-month trend data, genuinely Tier 1 like YouTube above.
  Replaces an earlier idea of wrapping
  [github.com/iamaris/kwplanner](https://github.com/iamaris/kwplanner):
  investigated and rejected — that project's last commit was 2021,
  built against the legacy AdWords API Google fully decommissioned in
  April 2022. See "Keyword Planner setup" below — this one needs
  meaningfully more setup than every other source here.

## The anti-detect fetch tier (Botasaurus)

Plain Playwright is itself detectable — `navigator.webdriver`, CDP
artifacts, and other automation tells that a real bot-detection system
(Cloudflare, Datadome, PerimeterX) checks for. For a target that's known
to sit behind one of those (not just "needs JavaScript rendered," which
`needs_js` already covers), set `needs_antibot: true` on its
`ScrapeTarget` instead. That routes the fetch through
[Botasaurus](https://github.com/omkarcloud/botasaurus)
(`app/scraping/antibot.py`), which drives a real, unmodified Chrome
directly over the DevTools Protocol rather than through Selenium/
Playwright's automation layer — evaluated and verified against a live
bot-detection demo page (browserscan.net/bot-detection) while building
this, real Docker build included, not just read about.

This needs a real Google Chrome binary on the image (Dockerfile) — a
different thing from the Chromium build Playwright already bundles; that
is the actual anti-detection mechanism, not an oversight. `needs_js` and
`needs_antibot` are meant to be mutually exclusive per target — pick
whichever is the true minimum for that site, same "don't reach for the
heavy tool unless the target actually needs it" reasoning `fetch.py`
already documents for `needs_js` itself.

## The Router Agent

Leave *both* `needs_js` and `needs_antibot` unset on a `ScrapeTarget`
(the default for a target you add without specifying them) and
`app/scraping/router.py` decides for you, per target, the first time it's
fetched in a given worker process: a cheap plain `httpx` probe first,
then

- a 403/429/503 status or a literal challenge-page marker (Cloudflare,
  Datadome, PerimeterX, Distil/Imperva, Incapsula) → `needs_antibot`
- otherwise, too little real visible text once `<script>`/`<style>`
  content and tags are stripped out (a JS-mounted shell, not a thin real
  page — calibrated against a real "needs JS" demo page vs. real
  `books.toscrape.com` listing pages while building this) → `needs_js`
- otherwise, plain `httpx`

Setting *either* flag explicitly on a target opts it out of this
entirely — the router only ever runs for a target the operator hasn't
already made a call on (see `router.py`'s own docstring). The decision is
cached in memory for that worker process's lifetime, not persisted across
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
`apps/api` has always used for these:

- **Google Trends**: `GOOGLE_TRENDS_CONNECTOR_ENABLED=true`. No account
  needed; accepting `pytrends`' ToS exposure at whatever volume you run
  it at is the actual decision.
- **Reddit**: register a free "script" app at reddit.com/prefs/apps, then
  `REDDIT_CONNECTOR_ENABLED=true`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`.
- **Web scraping**: on by default (`SCRAPE_CONNECTOR_ENABLED=true`),
  pointed at two `books.toscrape.com` category pages — a real site built
  specifically for scraping practice (no `robots.txt`, "We love being
  scraped!" on every page), not a production target. Add real targets via
  `SCRAPE_TARGETS_JSON` — each URL you add is your own robots.txt/ToS
  decision, the same way the two flags above are. The two shipped
  targets pin `"needs_js": false, "needs_antibot": false` explicitly
  (both are known-static pages); omit both fields on a target you add to
  let the Router Agent (see above) decide instead, or set either one
  yourself if you already know which tier it needs.
- **Amazon**: get a free API key at
  [omkarcloud/amazon-scraper](https://github.com/omkarcloud/amazon-scraper),
  then `AMAZON_CONNECTOR_ENABLED=true`, `AMAZON_SCRAPER_API_KEY=...`.
- **TikTok**: get a free API key at
  [omkarcloud/tiktok-scraper](https://github.com/omkarcloud/tiktok-scraper),
  then `TIKTOK_CONNECTOR_ENABLED=true`, `TIKTOK_SCRAPER_API_KEY=...`.
- **YouTube**: enable "YouTube Data API v3" on a free Google Cloud
  project (console.cloud.google.com/apis/library/youtube.googleapis.com,
  no billing required), then `YOUTUBE_CONNECTOR_ENABLED=true`,
  `YOUTUBE_API_KEY=...`.
- **Keyword Planner**: see "Keyword Planner setup" below — five
  credential fields, not one, plus a manual Google review step.

## Keyword Planner setup

This is the one source here with real setup, not just "paste in a key" —
worth walking through end to end since two of the five steps aren't
obvious from Google's own docs alone.

1. **A Google Ads manager (MCC) account.** Free, at
   [ads.google.com/home/tools/manager-accounts](https://ads.google.com/home/tools/manager-accounts/).
   Developer tokens are issued at the manager-account level.
2. **Apply for a developer token** via that account's API Center
   (`ads.google.com/aw/apicenter`). If you're an individual rather than a
   registered company, put "Individual" as the company name and a real,
   working URL (a GitHub or LinkedIn profile) — Google rejects placeholder
   URLs. You'll land on **Test Account Access** first automatically; **Basic
   Access** (needed for real search-volume data, not just sandbox test
   accounts) is a separate, manual Google review — no fixed turnaround
   time, and they may email you for clarification.
3. **An OAuth2 "Desktop app" client** — a *different*, free Google Cloud
   step: create/select a project in Cloud Console, enable "Google Ads
   API" under APIs & Services, then create an OAuth client ID of type
   **Desktop app** under Credentials. Download the resulting
   `client_secret_....json` — its `client_id`/`client_secret` go into
   `KEYWORD_PLANNER_CLIENT_ID`/`KEYWORD_PLANNER_CLIENT_SECRET`. This step
   doesn't depend on step 2's review finishing — do it in parallel.
4. **Generate a refresh token** — a one-time OAuth consent flow only you
   can do (it opens a real browser, you log into your own Google account,
   you click Allow). Run, on your own machine (not inside Docker — it
   needs a real browser):
   ```bash
   python -m pip install google-auth-oauthlib
   python scripts/generate_google_ads_refresh_token.py "C:\path\to\client_secret_....json"
   ```
   Log in as whichever account is the *manager* of your Ads MCC account
   from step 1. The script prints a refresh token — put it in
   `KEYWORD_PLANNER_REFRESH_TOKEN`. It doesn't expire under normal use, so
   this only needs doing once.
5. **Find your customer ID** — the manager account's own ID, shown at the
   top of the Google Ads UI once you're logged into it, e.g. `123-456-7890`.
   Strip the dashes into `KEYWORD_PLANNER_LOGIN_CUSTOMER_ID` (leave
   `KEYWORD_PLANNER_CUSTOMER_ID` blank to default to the same account —
   the common case unless you're managing multiple client accounts under
   one MCC).

Once all five `KEYWORD_PLANNER_*` fields plus
`KEYWORD_PLANNER_CONNECTOR_ENABLED=true` are set, the connector runs —
though real search-volume numbers (as opposed to Google's bucketed
ranges for accounts with no ad-spend history) may depend on Basic Access
actually being approved; that's Google's own behavior to verify against
a real token, not something this codebase can control or fake around.

## Hosted-API sources & free-tier budgets

Amazon, TikTok, and YouTube each have a hard, external request cap — a
free omkar.cloud plan is 200 requests/month (Amazon) or 100/month
(TikTok); Google's own free quota for YouTube Data API v3 is 10,000
units/day (this connector spends 1 unit/call) as of when these were
written. All three numbers are small enough (YouTube's daily reset
included — a bug that loops the mostPopular call could still burn a
day's budget) that an unthrottled connector could spend a whole period's
budget in one run, so `app/quota.py` enforces the actual cap
independently of the beat schedule: a Redis-backed counter, keyed per
source per calendar month *or* per calendar day (`period="month"` for
Amazon/TikTok, `period="day"` for YouTube — matching each API's own
reset cadence), that each connector checks *before* spending a call.
Once a period's budget is claimed, the connector stops (and reports it
in its task result) rather than erroring — same `skipped_disabled`-style
degradability as a missing API key.

The shipped beat schedule (`app/celery_app.py`) is tuned to stay well
under all three caps at their default quotas: Amazon runs once/day across
3 seed search terms (~90 calls/month), TikTok runs once/day against the
trending-feed endpoint alone (~30 calls/month) rather than per-keyword
search, and YouTube runs every 6 hours against the mostPopular chart
alone (~4 units/day against a 500-unit self-imposed daily budget, itself
well under Google's real 10,000/day cap). If you upgrade any plan, raise
`AMAZON_SCRAPER_MONTHLY_QUOTA` / `TIKTOK_SCRAPER_MONTHLY_QUOTA` /
`YOUTUBE_DAILY_UNIT_BUDGET` to match — the guard reads the limit from
config, not a hardcoded number.

All three connectors were built directly against each API's own
published documentation (request/response shapes, endpoint paths,
field names for YouTube confirmed against Google's own video-resource
reference) — none has been exercised against a real API key yet (none
exists in this development environment), so the first real run with a
real key is the actual verification, the same situation `reddit.py`'s
own docstring describes for that connector. Keyword Planner
(`keyword_planner.py`) has no quota guard of its own — Google Ads API's
own Basic Access operation quota is far higher than this connector's one
call/day would approach, so `app/quota.py` isn't used there; it was
verified the same "built against the docs" way, field-by-field against
Google's own KeywordPlanIdeaService reference.

**Known gap, not introduced here**: Amazon's results land in
`staged_products` the same way a scraped product-listing page's do, but
nothing on `apps/api`'s side yet promotes `staged_products` rows into the
real product catalog or trend/product mapping — they're visible on
`/admin/ingestion` (staged, recent) and nothing further. Pre-existing
gap from the `web_scraping` connector; `amazon.py` is just a second
producer now hitting the same dead end.
