# Which market comes next (audit of 2026-10-08)

> **Updated 2026-10-25:** the collectors no longer hard-code the United States. They read a market profile (US or IN: location,
> Google region and language, Amazon site, whether TikTok is collected) from `MARKET` (`apps/ingestion-engine/app/config.py`), and
> `infra/DEPLOY.md` "Switching the market" describes moving a server. A server still serves ONE market, and the tables below are
> still keyed by phrase without a market column, so the data-model point in this document stands.

We sell to US clients today. India and the UK have been planned since the beginning. This is what the code and the data providers support, what a second market costs,
and a recommendation. The decision (and the order) is the product owner's; the facts below are checked, not assumed.

## What already handles more than one country

| Part | State |
|---|---|
| Competitor prices (Google Shopping through DataForSEO) | **US, UK, India and Germany** are defined (`apps/api/app/pricing_markets.py`) and passed the phase 0 data check (10 of 10 products returned 40+ priced offers, `docs/COMPETITOR_PRICING_PHASE0.md`). Its tables carry a `location_code`, and `organizations.country` exists. Phase 2 of pricing is on hold. |
| Market Research screen | Offers worldwide, US, UK (GB), Canada, Australia, India and Germany among others (`apps/api/app/routers/research.py`). |
| DataForSEO Amazon data | Covers the United States, United Kingdom, India, Germany, Canada and Australia (the free `merchant/amazon/locations` list, checked 2026-10-08). |

## What is US-only today

Hard-coded United States in the collectors (location 2840, `geo="US"`, `en-US`, `amazon.com`):

| Where | What |
|---|---|
| `apps/ingestion-engine/app/connectors/google_trends.py`, `apps/forecasting-engine/app/connectors/google_trends.py` | Google Trends region and language |
| `apps/ingestion-engine/app/connectors/dataforseo_keywords.py`, `apps/forecasting-engine/app/connectors/dataforseo_clickstream.py` | Monthly search volumes and clickstream |
| `apps/ingestion-engine/app/connectors/amazon_products.py` | Amazon search: location 2840, language `en_US` |
| `apps/ingestion-engine/app/connectors/amazon_reviews.py`, `apps/api/app/routers/discovery.py` | `amazon.com` product links and review pages |
| `apps/ingestion-engine/app/connectors/apify_counters.py` | TikTok hashtag counts for country `US` |
| `apps/api/app/llm.py` (`GEOGRAPHY_TAXONOMY = ["US"]`), `apps/api/app/config.py` (`dataforseo_merchant_location_code`) | Geography fit of a trend; merchant default |
| News feeds (`apps/ingestion-engine/app/config.py`) | US trade publishers. Retail Gazette (UK) answers 403 to bots |

**The bigger gap is the data model, not the constants.** These tables are keyed by the search phrase alone, with no market: `raw_signals`, `staged_raw_signals`,
`keyword_market_trends`, `collector_seed_keywords`, `keyword_search_volume`, `social_hashtag_counters`, `amazon_listing_snapshots`, `amazon_review_samples` and `phrase_sentiment`.
"dog bed" in the UK and "dog bed" in the US would land on the same rows. Only the pricing tables (`merchant_search_prices`, `product_price_tracking`) carry a `location_code`.
A second market therefore needs a market column through those tables (migration with a default of US), the collectors run once per (phrase, market) for the clients
in that market, and every reader (Discover, scoring, forecasts, the digest) filters by the client's market.

## Cost of a second market

Per client phrase, per market, at today's prices: Google Trends explore $0.011 (past 7 days), the DataForSEO keyword volumes, an Amazon snapshot $0.003 about
weekly, buyer reviews $0.20 once a month, plus the competitor price checks. In round numbers a client's market-data cost for the phrases in a second market is the
same as in the first. Collection should run only for phrases of clients who are in that market, so cost grows with clients, not with the number of markets we list.

## Recommendation

1. **Follow the next real client.** If a UK or Indian client is signed or about to be, that market is next; nothing below changes the order.
2. **With no client yet, UK first.** Same language and spellings close to the US (so the LLM prompts, the query sets, the relevance filter and the news classifier
   need no translation), every data source we pay for covers it, pricing already passed its data check. India second: English, but search phrases are often mixed
   with Hindi words, prices are in INR with a very different price range (the budget to luxury bands would need rethinking), and Amazon India and
   Indian trade news feeds have not been tested at all.
3. **Do it as one change, not per connector:** add the market column and migration first (default `US`, so nothing changes for the existing client), then pass the market
   through the collectors, then the readers. A probe per source in the new market before enabling it (about $1 in total), the way the US sources were probed.

Not decided here: whether to localise the web app's currency and date formats (the pricing screens already show the market's currency).
