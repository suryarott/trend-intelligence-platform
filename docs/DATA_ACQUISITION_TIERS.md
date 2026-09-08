# Data Acquisition Strategy — 3-Tier Model

Source: a Gemini conversation the user brought in (PDF: "Ecommerce Data Ingestion Engine Architecture"), proposing a 3-tier data-acquisition strategy and a legal/compliance framework for a continuous ingestion engine. This document reconciles that proposal against what's *actually* in this repo — across both `apps/ingestion-engine` and `apps/api` — correcting the proposal's assumptions where reality differs, and records what changed on 2026-09-08 to close real gaps.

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
| Reddit | `apps/ingestion-engine/app/connectors/reddit.py` | Tier 1 | **Tier 1** ✅ | Official OAuth2 `client_credentials` API, no scraping. |
| YouTube | `apps/ingestion-engine/app/connectors/youtube.py` | Tier 1 | **Tier 1** ✅ | Official YouTube Data API v3 (`videos.list`), Google's own sanctioned endpoint. **New 2026-09-08.** |
| Keyword Planner | `apps/ingestion-engine/app/connectors/keyword_planner.py` | (the user proposed this *for* Tier 3) | **Tier 1** ⚠️ | Official Google Ads API (`KeywordPlanIdeaService`) — real search-volume/trend data, not first-party or curated content. Reclassified on request: the user asked about this for "our Tier 3 approach"; it's actually Tier 1, same category as Reddit/YouTube. **New 2026-09-08.** Also: rejected wrapping `github.com/iamaris/kwplanner` (dead since 2021, built against the now-decommissioned legacy AdWords API) — built fresh against Google's current client library instead. |
| Shopify | `apps/api/app/connectors/shopify.py` | Tier 3 (client OAuth) | **Tier 3** ✅ | Correctly scaffolded, blocked on a real Partner account (a business step, not a code gap). |
| Google Trends | `apps/ingestion-engine/app/connectors/google_trends.py` | (implied Tier 1 — "Official Google Trends") | **Tier 2** ⚠️ | `pytrends` is an *unofficial* client scraping `trends.google.com`'s public frontend. There is no official Trends API. Reclassified here, not moved — the connector itself is unaffected. |
| Amazon | `apps/ingestion-engine/app/connectors/amazon.py` | (implied Tier 1 — "an API call") | **Tier 2** ⚠️ | omkarcloud scrapes Amazon on our behalf and resells API access; not a licensed Amazon partnership. Vendor-mediated Tier 2. |
| TikTok | `apps/ingestion-engine/app/connectors/tiktok.py` | (implied Tier 1) | **Tier 2** ⚠️ | Same situation as Amazon — omkarcloud, not a TikTok partnership. |
| Web scraping | `apps/ingestion-engine/app/scraping/*` | Tier 2 | **Tier 2** ✅ | Direct scraping, matches the proposal exactly. |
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

## Open gaps (not closed in this pass)

- **robots.txt** — still not checked before fetching (carried over from `docs/INGESTION_AGENTIC_ARCHITECTURE.md`'s own FR2 gap). The Router Agent classifies fetch strategy but doesn't yet refuse a disallowed path.
- **Per-domain rate limiting** — today's flat sequential delay is compliant by construction (single-threaded), not by an enforced per-domain limiter. Matters once concurrent/bulk fetching exists.
- **Seed list is still file-based, not a live admin tool** — an analyst edits JSON and waits for a deploy; a genuine per-tenant, admin-UI-editable version (a DB table + `admin_sources.py`-style router) is a real feature, not attempted here.
- **Shopify (Tier 3 client uploads)** — blocked on obtaining a real Shopify Partner account + Admin API access, a business step outside this codebase's control.
- **Reddit's commercial-use question** — the PDF assumes a "commercial tier" Reddit API; this repo uses the free/script tier, and `reddit.py`'s own docstring already flags the 2023 pricing/ToS review as an open business decision, not a code gap.

## The tension worth restating

The user's own framing going into this ("I need to scrape as much data as possible") pulls against the PDF's own recommendation (Tier 2 scraping capped around 20%, Tier 1 doing the heavy lifting). This document doesn't resolve that tension — it's a product/risk decision, not an engineering one — but the honest tier mapping above is the input needed to make it deliberately rather than by default.
