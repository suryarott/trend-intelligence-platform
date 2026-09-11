# Data Acquisition Strategy — 3-Tier Model

Source: a Gemini conversation the user brought in (PDF: "Ecommerce Data Ingestion Engine Architecture"), proposing a 3-tier data-acquisition strategy and a legal/compliance framework for a continuous ingestion engine. This document reconciles that proposal against what's *actually* in this repo — across both `apps/ingestion-engine` and `apps/api` — correcting the proposal's assumptions where reality differs, and records what changed on 2026-09-08 and 2026-09-09 to close real gaps.

**2026-09-09**: Amazon/TikTok (omkarcloud-hosted vendor APIs) and the Botasaurus anti-detect fetch tier were both removed the same day — see "What changed 2026-09-09" below. The mapping table and every other section already reflects this; anything below referring to Amazon/TikTok/Botasaurus in the present tense is describing history, not current state.

## The 3 tiers

| Tier | Definition | Target mix (per source PDF) |
|---|---|---|
| **1 — Official/Licensed APIs** | A platform's own sanctioned API, or a genuine licensed partnership. No scraping, no vendor intermediary doing the scraping on your behalf. | ~70% |
| **2 — Public-Page Aggregation** | Publicly accessible, logged-out data — whether fetched directly (this repo's own scraper) or via a vendor that scrapes on your behalf and resells access as an API. | ~20% |
| **3 — First-Party & Curated Seed Data** | Data the operator/tenant already has (client catalog uploads, OAuth connectors) or analyst-curated content for cold-start. | ~10% |

The proposal's own legal framework, restated as engineering rules:
1. **No authentication walls** — never scrape behind a login, paywall, or CAPTCHA bypass.
2. **Factual extraction only** — structural parameters (price, category, keyword presence), not full creative text/images.
3. **Respect rate limits** — backoff, roughly 1 req/sec/domain.
4. **Stay logged out** — no session cookies, no authenticated scraping.
5. **Transform, don't reproduce** — convert raw HTML into structured signals; don't store/display raw scraped text beyond a short snippet.

## Honest current-state mapping

The PDF's own tier assignments don't all survive contact with what these sources actually are. Corrected:

| Source | Where | PDF would call it | Actually is | Why |
|---|---|---|---|---|
| Reddit | `apps/ingestion-engine/app/connectors/reddit.py` | Tier 1 | **Tier 1** ✅ | Official OAuth2 `client_credentials` API, no scraping. Application access submitted 2026-09-09 (Reddit's Responsible Builder Policy manual review), pending. |
| YouTube | `apps/ingestion-engine/app/connectors/youtube.py` | Tier 1 | **Tier 1** ✅ | Official YouTube Data API v3 (`videos.list`), Google's own sanctioned endpoint. **New 2026-09-08.** |
| Keyword Planner | `apps/ingestion-engine/app/connectors/keyword_planner.py` | (the user proposed this *for* Tier 3) | **Tier 1** ⚠️ | Official Google Ads API (`KeywordPlanIdeaService`) — real search-volume/trend data, not first-party or curated content. Reclassified on request: the user asked about this for "our Tier 3 approach"; it's actually Tier 1, same category as Reddit/YouTube. **New 2026-09-08.** Also: rejected wrapping `github.com/iamaris/kwplanner` (dead since 2021, built against the now-decommissioned legacy AdWords API) — built fresh against Google's current client library instead. Live-verified 2026-09-09: OAuth/auth chain works end to end, blocked only on Google's pending Basic Access review. |
| eBay | `apps/ingestion-engine/app/connectors/ebay.py` | — | **Tier 1** ✅ | Official Browse API, OAuth2 `client_credentials`. **New 2026-09-09**, replacing Amazon (below). |
| Etsy | `apps/ingestion-engine/app/connectors/etsy.py` | — | **Tier 1** ✅ | Official Open API v3, `x-api-key` auth. **New 2026-09-09**, replacing TikTok (below) — not a like-for-like swap (no free official TikTok read API exists), a substitution of *role* (a second real marketplace signal). |
| Shopify | `apps/api/app/connectors/shopify.py` | Tier 3 (client OAuth) | **Tier 3** ✅ | Correctly scaffolded, blocked on a real Partner account (a business step, not a code gap). |
| Google Trends | `apps/ingestion-engine/app/connectors/google_trends.py` | (implied Tier 1 — "Official Google Trends") | **Tier 2** ⚠️ | `pytrends` is an *unofficial* client scraping `trends.google.com`'s public frontend. There is no official Trends API. Reclassified here, not moved — the connector itself is unaffected. |
| ~~Amazon~~ | ~~`app/connectors/amazon.py`~~ | (implied Tier 1) | **Removed 2026-09-09** | Was vendor-mediated Tier 2 (omkarcloud scraping Amazon on our behalf); replaced by eBay above, not fixed in place. |
| ~~TikTok~~ | ~~`app/connectors/tiktok.py`~~ | (implied Tier 1) | **Removed 2026-09-09** | Same vendor situation as Amazon — also, its live 2026-09-09 check showed omkarcloud's own backend returning 500s regardless of key validity, a real demonstration of the fragility this removal was about. Replaced by Etsy above. |
| Web scraping | `apps/ingestion-engine/app/scraping/*` | Tier 2 | **Tier 2** ✅ | Direct scraping, matches the proposal exactly. No anti-detect fetch tier as of 2026-09-09 (Botasaurus removed) — a bot-walled target is now skipped rather than routed anywhere; see the ingestion-engine README's "Bot-walled targets" section. |
| Seed list | `apps/api/app/ingestion/seed_list.py` | Tier 3 | **Tier 3** ✅, but was a test fixture | Real mechanism, but until 2026-09-08 its own docstring called it "illustrative content to prove the pipeline," not a maintained cold-start tool. See below. |

## Compliance check against the 5 rules, as of 2026-09-08

| Rule | Status | Detail |
|---|---|---|
| No auth walls | ✅ | Nothing in `app/scraping/*` or any connector authenticates as a user. |
| Factual extraction only | ✅ (fixed) | Every connector stores a short, synthesized sentence (title, caption, one metric) **except** the web-scraping article path, which stored up to 2000 characters of actual article body — closer to reproduction than extraction. Fixed 2026-09-08: `run.py`'s `_article_to_signal()` now stores title + a ~200-char snippet (hard-capped at 500), matching every other connector's scale. |
| Respect rate limits | ✅ (today) | `scrape_request_delay_seconds` (2s, sequential, single-threaded) exceeds the suggested 1/sec floor. **Not yet per-domain** — fine while `run_scrape` processes targets one at a time; would need real per-domain throttling before any future concurrent/bulk-crawl phase (see `docs/INGESTION_AGENTIC_ARCHITECTURE.md` §5 step 5, Scrapy). |
| Stay logged out | ✅ | No cookies/session state used anywhere in `app/scraping/*`. |
| Transform, don't reproduce | ✅ (fixed) | Same fix as "factual extraction only" above — it's the same gap. |

## What changed 2026-09-08

1. **`app/scraping/run.py`** — the article-extraction path (`_article_to_signal()`) now stores title + a short snippet instead of up to 2000 characters of body text. Verified against a real `books.toscrape.com` page: raw_text dropped from ~2000 to ~220 characters, still enough signal for clustering.
2. **`app/connectors/youtube.py`** (new) — Tier 1, official YouTube Data API v3, `videos.list?chart=mostPopular`. 1 unit/call against a 10,000-unit/day free quota. Feature-flagged off by default (`YOUTUBE_CONNECTOR_ENABLED`, `YOUTUBE_API_KEY`). Scheduled every 6 hours (`celery_app.py`).
3. **`app/quota.py`** — extended to support a `period="day"` budget (YouTube's quota resets daily; Amazon/TikTok's reset monthly) alongside the existing `period="month"` default, plus a `cost` parameter for non-1-unit calls. Both existing callers (amazon.py, tiktok.py) are unaffected — verified against a real Redis container.
4. **`apps/api/app/ingestion/sources.py` + migration `0019_youtube_source.py`** — `youtube` registered as a valid engine source, same pattern as migration `0018`'s amazon/tiktok rows, with a `legal_basis` note explicitly contrasting it as genuinely Tier 1 (unlike amazon/tiktok's vendor-mediated Tier 2).
5. **`apps/api/app/ingestion/seed_list.py` + new `seed_signals.json`** — seed content moved out of a hardcoded Python list into a JSON file alongside it, re-read on every call (not cached at import). An analyst can now add/edit a cold-start entry by editing JSON, no Python change. Still needs a deploy to take effect — **not** yet a live-editable admin tool; see Open Gaps below.
6. **`app/connectors/keyword_planner.py`** (new, same day, separate follow-up) — Tier 1, official Google Ads API's `KeywordPlanIdeaService.GenerateKeywordIdeas`, including real month-by-month `monthly_search_volumes` history (up to 4 years available) — the actual trend-prediction-relevant data the user was after. Field shapes verified against Google's own API reference. Registered via migration `0020_keyword_planner_source.py`. Needs meaningfully more setup than every other source here (a manually-reviewed developer token, a one-time OAuth consent flow for a refresh token) — see the ingestion-engine README's full walkthrough and `scripts/generate_google_ads_refresh_token.py`. Not yet live-tested: Basic Access was still pending Google's review when this was written.

## What changed 2026-09-09

1. **Removed `app/scraping/antibot.py` (Botasaurus) and `app/connectors/amazon.py`/`tiktok.py` (omkarcloud)** in one change, at the user's request — carrying a real Chrome binary plus Botasaurus's seven-package dependency chain for one fetch tier, and depending on a vendor scraping two platforms on our behalf, was more risk than this service wants to own. A live check the same day (before removal) demonstrated exactly that risk concretely: TikTok's connector returned 500s from omkarcloud's own backend regardless of key validity — isolated via a 3-way auth-error comparison (no key vs. garbage key vs. real key), confirming it was omkarcloud's service failing, not our code.
2. **`app/scraping/router.py`** — the bot-wall detection heuristic stays (still useful signal), but with nothing to route a detected bot-wall to any more, `classify()` now raises `UnsupportedTargetError` instead of returning a routing decision. That error propagates through `run_scrape()`'s existing per-target failure isolation (`app/tasks.py`) the same as any other target failure — surfaced, not silently swallowed.
3. **`app/connectors/ebay.py` + `app/connectors/etsy.py`** (new) — Tier 1 replacements for Amazon/TikTok's *role* (a real marketplace signal), not like-for-like swaps: eBay's official Browse API (OAuth2 `client_credentials`) and Etsy's official Open API v3 (`x-api-key`). Both APIs' docs sites blocked automated fetches while building these — field shapes were cross-checked against GitHub-hosted mirrors of eBay's/Etsy's real OpenAPI specs instead of guessed at (Etsy's price object in particular: `{amount, divisor, currency_code}`, not a flat number — would have been a wrong assumption).
4. **`apps/api`**: migration `0021_ebay_etsy_sources.py` deletes the amazon/tiktok `trend_sources` rows and adds ebay/etsy ones; `sources.py`'s `ENGINE_SOURCES` updated to match. No amazon/tiktok data had ever reached `raw_signals`/`staged_products` in this environment (both connectors were only ever exercised via direct `fetch_signals()` calls during development), so this was a clean delete-and-replace, nothing to migrate forward. (Originally authored as `0021_ebay_etsy_replace_amazon_tiktok.py` — renamed after a real `alembic upgrade` failed: `alembic_version.version_num` is `varchar(32)`, and the original 36-character revision id didn't fit. A real bug, caught by actually running it, not a style choice.)
5. **Reddit developer access** — applied for via Reddit's current process (self-service registration closed since Reddit's November 2025 "Responsible Builder Policy"; now a manual-review support ticket through the Reddit Data API Wiki's contact form). Application submitted 2026-09-09, including a public GitHub Gist of `reddit.py` (no secrets) as the requested "link to source code," since the actual repo is private. Pending Reddit's review.
6. **Keyword Planner live-verified** — ran the connector for real (not just structurally, as in the 2026-09-08 entry above) once the user obtained a developer token, OAuth refresh token, and login customer ID. Result: the full OAuth/auth chain works correctly against Google's real servers; the actual `GenerateKeywordIdeas` call is rejected with `DEVELOPER_TOKEN_NOT_APPROVED` — expected, since the developer token is still at Test Account access, not the Basic Access needed for real (non-test) accounts. Nothing to fix in code; purely blocked on Google's pending review.
7. **Reddit rejected** — the application from item 5 above came back rejected, with a generic "not in compliance with Reddit's Responsible Builder Policy and/or lacks necessary details" and no specifics. Most likely causes, reconstructed from the actual submitted text: the honest "benefit to Redditors" answer effectively said "none — read-only, external commercial product," which is close to the exact pattern the policy exists to screen for; and the only evidence offered of a real business was a single-file Gist, no live product URL. Still open — either a reply to the same ticket asking for specifics, or a resubmission with real substantiation, whichever the user pursues.

## What changed 2026-09-11

1. **Etsy live-verified against a real key**, and it caught two real gaps `etsy.py` had built against the docs alone: `x-api-key` needs the keystring *and* the shared secret, colon-joined (`keystring:secret`) — a keystring-only header gets a real 403 "Shared secret is required," contradicting what a ping-endpoint example in Etsy's own docs implied. Also: the search response includes a full `description` and a real `url` per listing, both wrongly assumed absent (description was assumed to need a separate per-listing fetch). Fixed in `etsy.py`/`config.py` (new `etsy_api_secret` setting) and re-verified against real Etsy data — real prices, real listing URLs, real descriptions.
2. Etsy's own app-registration form turned out to require a Website URL — not available (no live product site yet). Resolved by publishing an honest, real one-page description of the platform (not a fabricated "launched" site — plainly framed as in development) and using that page's real URL for the required field, rather than a placeholder or an unrelated link.
3. Investigated a third-party "free keyword tool" (tools.wordstream.com, owned by LocalIQ/Gannett) the user found as a possible low-friction alternative while Keyword Planner's Basic Access is pending — rejected. Live-tested: the bare query-string URL the user found returns no data at all (it's a client-rendered lead-gen funnel needing real form interaction, not a hittable endpoint), there's no documented API or ToS carve-out for automated use, and the data itself is third-party *estimates*, lower-provenance than the real Keyword Planner connector already built and verified. Would have reintroduced the exact "fragile third-party tool" risk category removed on 2026-09-09.

## Open gaps (not closed in this pass)

- **robots.txt** — still not checked before fetching (carried over from `docs/INGESTION_AGENTIC_ARCHITECTURE.md`'s own FR2 gap). The Router Agent classifies fetch strategy but doesn't yet refuse a disallowed path.
- **Per-domain rate limiting** — today's flat sequential delay is compliant by construction (single-threaded), not by an enforced per-domain limiter. Matters once concurrent/bulk fetching exists.
- **Seed list is still file-based, not a live admin tool** — an analyst edits JSON and waits for a deploy; a genuine per-tenant, admin-UI-editable version (a DB table + `admin_sources.py`-style router) is a real feature, not attempted here.
- **Shopify (Tier 3 client uploads)** — blocked on obtaining a real Shopify Partner account + Admin API access, a business step outside this codebase's control.
- **Reddit's commercial-use question** — the PDF assumes a "commercial tier" Reddit API; this repo uses the free/script tier, and `reddit.py`'s own docstring already flags the 2023 pricing/ToS review as an open business decision, not a code gap.

## The tension worth restating

The user's own framing going into this ("I need to scrape as much data as possible") pulls against the PDF's own recommendation (Tier 2 scraping capped around 20%, Tier 1 doing the heavy lifting). This document doesn't resolve that tension — it's a product/risk decision, not an engineering one — but the honest tier mapping above is the input needed to make it deliberately rather than by default.
