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
- **Web scraping** (`app/scraping/`) — new. Two-tier fetch (`httpx` first,
  Playwright for targets that declare or get classified `needs_js`), then
  either a structured product extraction (`app/scraping/products.py` —
  JSON-LD for real e-commerce sites, or a named per-site parser) or, for
  anything that isn't a product listing, `trafilatura`-based article-text
  cleaning. Used to be a three-tier fetch with a Botasaurus-driven
  anti-detect tier for bot-walled targets — removed 2026-09-09, see "The
  Router Agent" below for what a bot-walled target does instead now.
- **eBay** (`app/connectors/ebay.py`) and **Etsy**
  (`app/connectors/etsy.py`) — new, replacing the old omkarcloud-hosted
  Amazon/TikTok connectors (also removed 2026-09-09, same day as
  Botasaurus — see `docs/DATA_ACQUISITION_TIERS.md` at the repo root).
  Both are genuinely official marketplace APIs — eBay's OAuth2
  `client_credentials` Browse API, Etsy's `x-api-key` Open API v3 — not a
  vendor scraping a platform on our behalf. See "Turning sources on"
  below for setup.
- **YouTube** (`app/connectors/youtube.py`) — new. Calls the *official*
  YouTube Data API v3 directly — no vendor scraping the platform on our
  behalf. See "Turning sources on" below, and
  [docs/DATA_ACQUISITION_TIERS.md](../../docs/DATA_ACQUISITION_TIERS.md)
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
  targets pin `"needs_js": false` explicitly (both are known-static
  pages); omit it on a target you add to let the Router Agent (see above)
  decide instead, or set it yourself if you already know.
- **eBay**: register a free app at
  [developer.ebay.com/my/keys](https://developer.ebay.com/my/keys)
  (instant, no approval wait) for an "App ID"/"Cert ID" pair, then
  `EBAY_CONNECTOR_ENABLED=true`, `EBAY_CLIENT_ID=...`, `EBAY_CLIENT_SECRET=...`.
- **Etsy**: create a free app at
  [etsy.com/developers/your-apps](https://www.etsy.com/developers/your-apps)
  — a short app-review step, not fully instant, but nowhere near Reddit's/
  Google Ads' review process. Requires a Website URL (Etsy's own form
  marks it required); if you don't have a live product site yet, a
  simple honest one-pager describing what you're building is enough —
  it doesn't need to be more than that. Once approved, the app page
  shows **both** a keystring and a shared secret — you need both:
  `ETSY_CONNECTOR_ENABLED=true`, `ETSY_API_KEY=<keystring>`,
  `ETSY_API_SECRET=<shared secret>`. A keystring-only header gets a real
  403 from Etsy's API (live-verified 2026-09-11) — this isn't optional
  the way a "secret" name might suggest.
- **YouTube**: enable "YouTube Data API v3" on a free Google Cloud
  project (console.cloud.google.com/apis/library/youtube.googleapis.com,
  no billing required), then `YOUTUBE_CONNECTOR_ENABLED=true`,
  `YOUTUBE_API_KEY=...`.
- **Keyword Planner**: see "Keyword Planner setup" below — five
  credential fields, not one, plus a manual Google review step.
- **DataForSEO Keywords**: pay-as-you-go account at
  [app.dataforseo.com](https://app.dataforseo.com), then
  `DATAFORSEO_CONNECTOR_ENABLED=true`, `DATAFORSEO_LOGIN`,
  `DATAFORSEO_PASSWORD` from the API Access tab (distinct from your
  account login). Real (small) dollar cost per call, not a free quota —
  see `dataforseo_keywords.py`'s own docstring.
- **Apify social** (Reddit, Instagram, TikTok, X, Facebook, YouTube,
  Pinterest, Threads, Snapchat): see "Apify social setup" below — read
  it before flipping this on, it's a materially different risk category
  from every connector above it.
- **Slack** (your own workspace only): see "Slack setup" below.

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
| Facebook | `apify/facebook-posts-scraper` | public page URLs only (`APIFY_FACEBOOK_PAGES`) | 2.00 |
| YouTube | `streamers/youtube-scraper` | keyword search | 2.40 |
| Pinterest | `bovi/pinterest-scraper` | keyword search | 2.80–5.00 |
| Threads | `themineworks/threads-scraper` | keyword search, one query per run | 2.00 |
| Snapchat | `maximedupre/snapchat-user-spotlight-scraper` | public usernames only (`APIFY_SNAPCHAT_PROFILES`) | 2.65 |

Every Actor was verified logged-out and pay-per-result (no monthly
rental) against its own Store page before building. Things worth knowing:

- **Facebook and Snapchat can't do trend discovery.** Neither Actor
  supports keyword search logged-out. Facebook ships with six large
  public brand pages (brand signal); Snapchat ships with no usernames and
  is skipped until you add real ones — its Actor also has only ~4
  monthly users, the thinnest dependency here.
- **Pinterest's Actor is thinly used** — the only well-rated one is a
  $35/month rental. Swap if it proves unreliable (its parser in
  `apify_social.py` is coupled to its output schema).
- **X needs a paid Apify plan in practice**: free users get 5 runs/month
  of 10 items, against the Actor's own 50-tweet minimum.
- **Cost**: `APIFY_MAX_ITEMS_PER_PLATFORM` (50) × 8 seeded platforms,
  once/day, is roughly $29/month worst case — beyond the $5 free credit.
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
four real gaps, all since fixed — Facebook's run succeeded but the single
long-held HTTP call dropped before returning it (runs are now started,
polled, then read, so a dropped connection just retries); Reddit's vote
and comment counts only exist with `includeMediaLinks`, and without its
`skip*` flags most paid items were community/comment records; Pinterest's
`maxItems` turned out to be per keyword; and Pinterest search returns no
repin counts, now stored as NULL engagement rather than a misleading 0.

## Slack setup

Reads channels in **your own Slack workspace** that you've invited the
bot into — e.g. a `#trend-watch` channel where your team posts things
they're seeing. Your own workspace only: Slack's API terms forbid
persistently storing another organization's data or using it to benefit
other organizations, which is what this pipeline does with every signal.
`SLACK_TEAM_ID` enforces that — the connector refuses any token whose
workspace doesn't match.

1. At [api.slack.com/apps](https://api.slack.com/apps): **Create New App →
   From a manifest**, pick **your own workspace**, and paste:
   ```yaml
   display_information:
     name: Trend Intelligence Reader
   features:
     bot_user:
       display_name: trend-reader
       always_online: false
   oauth_config:
     scopes:
       bot:
         - channels:read
         - channels:history
         - groups:read
         - groups:history
   settings:
     org_deploy_enabled: false
     socket_mode_enabled: false
     token_rotation_enabled: false
   ```
   Read-only scopes: list channels and read their history, public and
   private. The bot can only read channels it's been invited into.
2. **Install to Workspace**, then copy the **Bot User OAuth Token**
   (`xoxb-...`) from "OAuth & Permissions" into `SLACK_BOT_TOKEN`.
3. **Find your team ID** — run this with your token and copy `team_id`
   (starts with `T`) into `SLACK_TEAM_ID`:
   ```bash
   curl -H "Authorization: Bearer xoxb-your-token" https://slack.com/api/auth.test
   ```
4. **Invite the bot** into each channel it should read: `/invite @trend-reader`.
5. Set `SLACK_CONNECTOR_ENABLED=true`, then enable `slack` in Admin → Sources.

Runs every 6 hours with a 12-hour lookback (one missed run doesn't lose
messages; re-fetched ones dedupe). Top-level messages only — thread
replies aren't read, but their count adds to the parent's engagement.
Stores a ~200-char snippet, the channel name and reply/reaction counts;
user mentions become `@someone` and no author identity is ever stored.
Because the app lives in the same workspace it's installed in, it counts
as an internal app and keeps Slack's normal rate limits (not the 2025
1-request/minute throttle on distributed non-Marketplace apps).

Not yet live-tested — no Slack workspace exists in this environment. The
flow was verified against a mocked Slack API; the first real run is the
actual verification.

## Free-tier budgets

Etsy and YouTube each have a hard, published request cap: Etsy's Open
API v3 free tier is 10,000 requests/24h (10/sec), Google's free quota for
YouTube Data API v3 is 10,000 units/day (this connector spends 1
unit/call). Both numbers are small enough that an unthrottled connector
could burn a whole period's budget in one run, so `app/quota.py` enforces
the actual cap independently of the beat schedule: a Redis-backed
counter, keyed per source per calendar day, that each connector checks
*before* spending a call. Once a period's budget is claimed, the
connector stops (and reports it in its task result) rather than
erroring — same `skipped_disabled`-style degradability as a missing API
key. eBay's Browse API is application-level-quota'd by eBay themselves
(no single small published number the way Etsy's is) — `ebay.py` has no
`app/quota.py` guard of its own; its actual usage (a handful of
requests/day) is nowhere near whatever eBay's own limit is regardless.

The shipped beat schedule (`app/celery_app.py`) runs eBay/Etsy once/day
each (marketplace listings don't shift meaningfully hour to hour) and
YouTube every 6 hours against the mostPopular chart alone (~4 units/day
against a 500-unit self-imposed daily budget, itself well under Google's
real 10,000/day cap). If you need more of Etsy's budget, raise
`ETSY_DAILY_QUOTA` to match your actual plan — the guard reads the limit
from config, not a hardcoded number.

eBay/Etsy/YouTube were all built directly against each API's own
published documentation (request/response shapes, endpoint paths — eBay
and Etsy's official docs sites both blocked automated fetches while
building this, so their exact field shapes were cross-checked against
GitHub-hosted mirrors of their real OpenAPI specs instead; YouTube's
against Google's own video-resource reference). Keyword Planner
(`keyword_planner.py`) also has no quota guard of its own — Google Ads
API's own Basic Access operation quota is far higher than this
connector's one call/day would approach.

**Etsy live-verified 2026-09-11**, and it caught two real gaps the docs
alone didn't surface: `x-api-key` actually needs the keystring *and* the
shared secret, colon-joined (a keystring-only header gets a real 403 —
see `etsy.py`'s own docstring), and the search response includes a full
`description` and a real `url` per listing that were both wrongly
assumed absent. Fixed and re-verified against real data (real prices,
real listing URLs). eBay and YouTube haven't been exercised against a
real key yet — the same "first real run is the actual verification"
situation `reddit.py`'s own docstring describes.

**Known gap, not introduced here**: eBay's results land in
`staged_products` the same way a scraped product-listing page's do, but
nothing on `apps/api`'s side yet promotes `staged_products` rows into the
real product catalog or trend/product mapping — they're visible on
`/admin/ingestion` (staged, recent) and nothing further. Pre-existing gap
from the `web_scraping` connector; `ebay.py` is just a producer now
hitting the same dead end.
