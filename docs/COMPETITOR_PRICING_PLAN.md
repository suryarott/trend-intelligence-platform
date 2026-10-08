# Competitor price analysis: implementation plan

Status: **phase 0 done 2026-10-04** ([result](COMPETITOR_PRICING_PHASE0.md): gate passed in the US, UK, India and Germany, three design changes below marked *revised*); **phase 1 built 2026-10-04 and deployed** (section 16); **phase 2 built and tested locally 2026-10-09, not deployed** (section 17); phases 3 and 4 not built. Owner: *unassigned*.

## 1. The goal in one paragraph

A client sees, for every product they sell, **where their price sits against the market**:
the cheapest, middle and dearest seller, who those sellers are, how far above or below the
middle the client is, and how that has moved over the last weeks. They get an alert when a
competitor undercuts them or the market moves. The system only advises. It never changes a price.

## 2. What exists today (and what it is missing)

| Piece | State | Where |
|---|---|---|
| Client's own price | Stored per product (`products.price`, numeric 10,2, migration 0046). Collected at import and manual add. | `apps/api/app/models.py` |
| Google Shopping lookup | Built and live. Searches the product name, the client **confirms which listing is theirs**, then pulls its sellers. | `app/connectors/dataforseo_merchant.py`, `app/tasks/product_enrichment.py` |
| What the lookup keeps | Full seller list in `product_enrichments.details` (name, url, price, currency, availability, rating) and a summary in `products.attributes["market"]` (`price_min`, `price_max`, `sellers_count`, `fetched_at`). | same |
| Cost | $0.002 per Merchant task at priority 2 (about 1 minute), priority 1 is half price but up to 45 minutes. A full match is 2 tasks, about $0.004 per product (seen live 2026-09-27). | connector docstring |
| Safety | Per-organisation daily cap (`dataforseo_merchant_enrichments_per_org_per_day`, 50). Nothing is written to a product until a person picks the listing. | `app/config.py` |
| Missing | **One-off only: no history, no refresh, no comparison with the client's price, no screen, no alerts.** A seller list from three weeks ago is shown as if current. | |

So this is not a new integration. It is: re-read the market on a schedule, store each reading,
compute the comparison, and show and alert on it.

### What the live system showed (read 2026-10-04, Cricket Bat in the "Sporting Goods" workspace)

- The Google Shopping **search** returned several priced offers, each with a seller name: for example
  $399.25 (zeesports.co), $489 (Bolt Cricket), $1,254.99 (TopCricketStore), $275.99 (zeesports.co) and
  $65.39 (A2 Cricket). Cost $0.004 for the whole lookup.
- The listing the client confirmed ("Premium Kashmir Willow Cricket Bat") came back from `product_info`
  with **zero sellers and no price range**.
- Two lessons. First, a confirmed listing often has no multi-seller data, so seller lists from
  `product_info` cannot be the main source. Search offers (price and seller on every result) are.
  Second, search results for a generic name mix very different products (a $65 Kashmir-willow bat and a
  $1,255 English-willow bat), so a raw min, median and max would mislead. Offers must be **filtered for
  similarity** before any number is shown (D1).

## 3. Design decisions

**D1. Similar offers from search are the main evidence; confirmed-listing sellers are a bonus.**
- **Similar offers (default, zero effort).** Each refresh runs a Google Shopping `products` search on the product's search phrase (already extracted for every product, `attributes.search_query`) and keeps **every priced offer** the search returns (phase 0 measured 40 to 61 per search, each with a seller name). *Revised after phase 0:* offers are **not excluded by title similarity**, because real comparables often have brand-led titles that a threshold would delete, and it barely catches bad matches. Title similarity only **ranks the five "closest matches"** shown beside the market band. The screen says "Based on 48 offers from 26 sellers". The existing parser keeps only the top 6, so a variant that keeps all offers is needed.
- **Confirmed listing (bonus, one click).** If the client confirms the exact listing in the existing flow, that listing's title and price anchor the similarity filter (offers within a tight band of its price rank first), and when `product_info` does return sellers they are added as a second, more exact source. When it returns none, as it did for the Cricket Bat, nothing breaks.
- **Labels, never guesses.** Every figure shows how many offers it rests on and a confidence level (section 5). Seller-by-seller tables appear only for offers that passed the similarity filter.

**D2. A shared price cache plus private tracking.** A listing's seller prices are public market data, not client data. Store them once per listing in a global table (like `keyword_search_volume`), and keep only *which listing a client tracks* in a tenant-scoped table. Two clients selling the same item share one paid call. The comparison with the client's own price is computed per client at read time.

**D3. Refresh weekly by default.** Retail prices move slowly and the data is paid. Weekly costs about $0.10 per product per year. Daily refresh is an option per product (a "watch" flag, capped to 10 per client).

**D4. Robust statistics, not averages.** One bundle or accessory priced at $3 would wreck a mean. Use the median and the 25th to 75th percentile band. *Revised after phase 0:* drop only prices below 25% or above 400% of the median (the earlier 40% to 250% rule deleted genuine premium products and kept only 71% to 79% of offers; the new rule keeps 87% to 96%), and list the dropped ones separately as "excluded outliers". Because a market mixes tiers (the 75th percentile is typically 2.3 to 3 times the 25th), show **where the client sits as a percentile** and the closest matches, not only the gap to the median.

**D5. Advisory only.** No price is ever pushed to a store. Suggestions are text such as "You are 18% above the market median" with the evidence beside them.

**D7. Built for several markets from the first day, launched in the US.** Every table below carries a market (`location_code`, `language_code`) and a currency, and the client's market comes from their organization, not from a global setting. The US launches first; the UK, India and Europe follow without a redesign (section 5b).

**D6. Same house rules as the rest of the platform.** Tenant isolation with row-level security, per-client daily and weekly spend caps, a kill switch, collector runs visible in Admin → Monitoring, versioned rules for anything that feeds scoring, and tests that fail without the code.

## 4. Data model (migration 0052, names are proposals)

```sql
-- Global: one reading of one Google Shopping listing's sellers. No organisation id.
CREATE TABLE merchant_listing_prices (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  listing_id    text        NOT NULL,                 -- Google Shopping product_id
  location_code int         NOT NULL,                 -- market, e.g. 2840 US, 2826 UK
  captured_at   timestamptz NOT NULL DEFAULT now(),
  currency      text,
  sellers       jsonb       NOT NULL,                 -- [{name,url,price,availability,rating}]
  seller_count  int         NOT NULL,
  cost_usd      numeric(10,4) NOT NULL DEFAULT 0
);
CREATE INDEX ON merchant_listing_prices (listing_id, location_code, captured_at DESC);

-- Global: search offers for a phrase in one market (the main source, D1).
CREATE TABLE merchant_search_prices (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  keyword text NOT NULL, location_code int NOT NULL, currency text,
  prices jsonb NOT NULL,                              -- [{price,seller,title}] top 20
  captured_at timestamptz NOT NULL DEFAULT now(), cost_usd numeric(10,4) NOT NULL DEFAULT 0
);
CREATE INDEX ON merchant_search_prices (keyword, location_code, captured_at DESC);

-- Tenant-scoped (RLS): what each client tracks.
CREATE TABLE product_price_tracking (
  product_id      uuid PRIMARY KEY REFERENCES products(id),
  organization_id uuid NOT NULL REFERENCES organizations(id),
  tier            text NOT NULL,                      -- 'search_offers' | 'listing'
  location_code   int  NOT NULL,                      -- the client's market (from the organization)
  language_code   text NOT NULL DEFAULT 'en',
  listing_id      text,                               -- from the confirmed enrichment, optional
  frequency_days  int  NOT NULL DEFAULT 7,
  status          text NOT NULL DEFAULT 'active',     -- active | paused | needs_rematch
  last_checked_at timestamptz, last_error text
);
```

Comparison results are **computed at read time** from the latest two or three readings plus
the client's current `products.price`, so there is no stale "position" column to keep in sync.
History for the sparkline is the median of each stored reading.

Two columns are added to `organizations`: `country` and `currency` (default `US` and `USD`), set at
onboarding. `products.price` is read in the organization's currency.

Grants follow the existing pattern: the API role reads and writes tracking, writes the global
tables; admins read.

## 5. Computation (pure functions, fully unit-tested)

For one reading and the client's own price `p`:

- `clean` = prices after the outlier rule (D4); `seller_count` is kept before and after.
- `min`, `p25`, `median`, `p75`, `max` of `clean`.
- **Price index** = `p / median` (1.00 means at the median).
- **Position** *(revised in the phase 1 build)* = where `p` falls against the 25th to 75th percentile band: **Low end** (under the 25th), **Typical range**, **High end** (over the 75th), plus "cheaper than N% of the offers". The earlier rule (index under 0.90 / 0.90 to 1.10 / over 1.10) would have called nearly every product below or above, because the middle half of a real market spans 2.3 to 3 times in price. The index itself is still shown.
- **Gap to cheapest** = `p - min`, and the cheapest seller's name.
- **Trend** = change of the median over the last 30 and 90 days when at least two readings exist; otherwise "not enough history yet".
- **Confidence** *(revised)* = High for 20 or more offers from 8 or more sellers, Medium for 8 or more offers from 3 or more sellers, Low otherwise. Shown next to every number.

Edge cases: own price missing (show the market only and ask for the price); currency mismatch
(convert nothing, show "prices in USD, yours in X" and skip the index); one seller only (no
median, show the single price); listing gone (status `needs_rematch`, client notified); all
sellers out of stock (flagged, not hidden).

## 5b. Markets: US now, then UK, India and Europe

Checked 2026-10-04 with DataForSEO's free locations list: the Google Shopping data lists the
United States (2840), United Kingdom (2826), India (2356), Germany (2276), France (2250), Italy (2380),
Spain (2724), the Netherlands (2528), Ireland (2372), and more. **A location being listed does not prove
coverage**, so phase 0 measures each target market on real products before it is switched on.

| Topic | Decision |
|---|---|
| Where the market comes from | A country picker in onboarding (US, UK, India, Germany, France and so on). Today's "Where you sell" has broad regions only (for example "European Union and UK"), which is too coarse for prices. |
| Currency | Prices are shown in the market's currency (USD, GBP, INR, EUR) and **never converted**. A client's own price is read in their organization's currency. Comparing across currencies is refused with a clear message. |
| Europe | Priced per country, not as one "Europe": Germany and France are separate markets with separate readings. A client selling in three countries uses three markets and costs three times as much per product. |
| India | Prices in INR; Google Shopping coverage is the least certain, so India is gated on its phase 0 result. DataForSEO's Amazon merchant data is a candidate source to test for it. |
| Language | The market's language code is sent with each request. The similarity filter uses a multilingual comparison when the market is not English. |
| Caches | Shared caches are keyed by market too, so a US and a UK reading of the same phrase never mix. |
| Rollout | Each market has its own on/off switch in settings, enabled only after its phase 0 result is acceptable. |

## 6. Jobs and API

**Jobs** (API worker, same pattern as the enrichment poller; all skip suspended organisations):
1. `plan_price_checks`, hourly: find tracked products due for a check, dedupe by `listing_id` or search phrase against the global cache's freshness, post Merchant tasks in batches (the API accepts up to 100 per call), record cost against the per-client weekly cap.
2. `collect_price_checks`, every minute, folded into the existing enrichment poller: fetch finished tasks, parse, write the global reading, update `last_checked_at`.
3. `evaluate_price_alerts`, after each batch: compare the new reading with the previous one and fire the alert rules of section 8.

**Settings:** `COMPETITOR_PRICING_ENABLED` (kill switch), `PRICE_CHECKS_PER_ORG_PER_WEEK` (default 60), `PRICE_CHECK_PRIORITY` (2), `PRICE_DEFAULT_LOCATION_CODE` (US, 2840, used only when an organization has no country yet).

**Endpoints:**
- `GET /products/{id}/price-position`: latest comparison, seller table, history, confidence, tier.
- `POST /products/{id}/price-tracking` and `DELETE`: start or stop tracking; start uses the confirmed listing if there is one, else Tier B.
- `GET /pricing/overview`: one row per tracked product for the Pricing screen, filterable, with CSV export.
- `POST /products/{id}/price-tracking/rematch`: reopens the listing confirmation.

## 7. Screens

1. **Price position card on the product page** (beside the existing Market Trend card): your price, the market band drawn as a bar with your price marked, index, position badge, confidence, top 10 sellers (name, price, in stock, link), a median-over-time sparkline, last checked, and a "Confirm the exact listing" prompt on Tier B.
2. **Pricing screen** (new menu item): every tracked product with own price, market median, index, position badge, 30-day median change and last checked; sort by the biggest gap; filter Above or Below market; export CSV. Empty state explains how to start.
3. **Alert rules** (existing screen): new rule types, see section 8.
4. **Admin → Monitoring**: the three jobs appear automatically; add a small "price data cost this week" tile.

## 8. Alerts (reuse the existing webhook and email channels)

| Rule | Fires when |
|---|---|
| Undercut | A seller's price drops below the client's price by more than X% (default 5%) since the last reading |
| Market moved | The median moves by X% (default 10%) in either direction |
| Out of stock | The cheapest seller goes out of stock (the client may have room to raise) |
| Match lost | A tracked listing disappears |

One alert per product per rule per week at most, and none for dismissed or suspended clients.

## 9. Optional scoring link (phase 4, behind a new rule version)

Two ideas, both off until a new scoring version is published and Simulate shows them:
- **Competitive pressure** on restock: a market median falling more than 15% over 30 days trims the trend uplift, because a price war often precedes a demand shift.
- **Declared band vs real band:** compare the client's declared price position (budget to luxury) with where their products actually sit, and flag a mismatch in onboarding advice.

A real margin guard needs a **unit cost** field per product, which is not collected today.
Add it to the catalogue sheet only if the client agrees; until then no margin claims are made.

## 10. Phases, effort and exit criteria

Effort is my estimate in working days for one engineer with tests and live verification.

| Phase | Scope | Days | Done when |
|---|---|---|---|
| 0. Validate the data **(done 2026-10-04, $0.095)** | Run the similar-offers read (and the confirmed-listing read where possible) on 10 real products, including cricket bat and badminton, **in the US first and then the UK, India and Germany**. Record offers per product, price spread, how many survive the similarity filter, coverage and exact cost. Capture real responses as test fixtures. | 1 to 2 | We know what share of products get useful data in each market. **If under half in the US, stop and review the source. A market under half stays switched off.** |
| 1. Core | Migration, tracking, shared cache, weekly job, pure statistics, `price-position` endpoint, product card, tests | 5 | A confirmed product shows a correct comparison and history after two weekly runs, cost within the cap |
| 2. Overview and alerts | Pricing screen, CSV export, four alert rules, Monitoring tile | 4 | A client can scan their whole catalogue and receives an undercut alert in a staged test |
| 3. Quality | Confirmed-listing upgrade flow, rematch handling, outlier tuning from real data, Shopify own-price sync (the Shopify app already requests `read_products`) | 4 | Match-lost and own-price-stale cases handled; tuned thresholds documented |
| 4. Scoring (optional) | Competitive pressure input in a new rule version; unit cost and margin guard if wanted | 4 | Simulate shows the effect; published only on your decision |

Total for phases 1 to 3: about 13 working days after phase 0.

## 11. Cost model

- Per tracked product at weekly refresh: 1 task x $0.002 x 52 = **about $0.10 a year**; the one-time match is $0.004.
- 50 products: about $0.10 a week. 1,000 products across all clients: about $2 a week, and less when clients share listings (D2).
- Daily refresh for 10 watched products per client: about $0.14 a week extra.
- Hard stops: the per-client weekly cap, a global daily call cap, and the kill switch.

## 12. Tests and verification

- **Unit:** statistics, outlier rule, position and index thresholds, confidence levels, every edge case in section 5.
- **Parsing:** fixtures captured from real responses in phase 0.
- **Database:** tenant isolation (client A never sees client B's tracking), shared cache reuse across two clients, caps, suspended clients skipped, history ordering.
- **Jobs:** fake Merchant API for success, partial failure, listing gone, priority-1 slow tasks.
- **Live:** one run on two real products with the exact dollar cost reported, then a browser check of the card and the Pricing screen.
- Each new test must fail when its code is removed.

## 13. Risks and how they are handled

| Risk | Handling |
|---|---|
| Wrong product matched, so wrong comparison | Tier labels and confidence on every number; seller-level data only for confirmed listings; one-click rematch |
| Thin coverage for niche or local products | Phase 0 measures it first and gates the build; confidence says "Low" instead of guessing |
| Prices exclude shipping and tax | Say so on screen; compare like with like |
| Vendor outage or price change | Kill switch, caps, last good reading kept and dated, failures visible in Monitoring |
| Showing marketplace photos or seller names | Seller names and prices are market data shown only to the client who tracks the product; product photos are not shown from this feature (usage rights are an open question for the enrichment feature too) |
| Stale data presented as current | Every figure carries "last checked"; readings older than twice the refresh interval are greyed |
| Cost creep | Shared cache, weekly default, per-client cap, weekly spend tile |

## 14. Decisions (answered 2026-10-04)

Your direction: **launch in the US now; UK, India and Europe soon.** The answers below follow from that.

| # | Decision | Answer | Why |
|---|---|---|---|
| 1 | Country and currency | **US first, multi-market from day one.** Market and currency live on the organization; every cache and tracking row carries a market; no currency conversion. UK, India, Germany and France are added one at a time after their phase 0 check. | Adding markets later is a configuration change instead of a redesign (D7, section 5b). |
| 2 | Refresh default | **Weekly.** Daily only for up to 10 "watched" products per client. | Prices move slowly and every read is paid. Daily for everything is about 7 times the cost for little extra signal. |
| 3 | Show an unconfirmed market band? | **Yes, as "similar offers", with the count of offers used and a confidence level.** Seller-by-seller tables only for offers that passed the similarity filter. | The live Cricket Bat showed confirmed-listing sellers are often empty, while search offers are rich. Requiring confirmation would show nothing for many products. |
| 4 | Unit cost column | **Not now.** Keep the nine-column sheet. Revisit in phase 4 as an optional column. | Many clients will not share cost, the price comparison is useful without it, and no margin claims are made until it exists. |
| 5 | Other sources | **Google Shopping through DataForSEO only.** Measured in phase 0: Google Shopping already includes Amazon in the UK, India and Germany, but not in the US. DataForSEO's Amazon data ($0.003 a search, no seller names, no UK location) is an optional later add-on for the US only. | One source keeps the build small; the test cost $0.015. |
| 6 | Shopify own-price sync | **Phase 3, after the Shopify app is configured.** | Useful for keeping the client's own price current, but it depends on the Shopify app setup that is not done yet. |

## 15. What I would not build

Auto-repricing, scraping retailer sites directly, per-seller price history older than 90 days,
and any comparison that hides its confidence. Each adds legal, cost or trust risk for little
extra value at pilot stage.

## 16. Phase 1 as built (2026-10-04, local, not deployed)

What exists: migration `0052`, the statistics (`app/price_position.py`), the shared cache and jobs
(`app/tasks/price_checks.py`), the endpoints (`app/routers/pricing.py`), the market list
(`app/pricing_markets.py`) and the product-page card (`apps/web/components/PricePositionCard.tsx`).
Tests: 17 on the statistics (real fixtures from phase 0) and 15 against the database with a faked
Merchant API; a deliberate break of five rules was caught by the matching test each time. A live run
on two real products cost **$0.004** (two searches at $0.002); each came back in about a minute.

How it differs from the plan above, and why:

| Plan said | Built | Why |
|---|---|---|
| Three tables including `merchant_listing_prices` | Two: `merchant_search_prices` (global, with a pending/done/failed status and the task id) and `product_price_tracking` (tenant, RLS) | The confirmed-listing source is phase 3; the phase 0 data made search offers the main source |
| `last_checked_at` on tracking | Not stored; "due" and "fresh" come from the shared reading's capture time | The poller works on the shared table and cannot update tenant rows without a tenant; one source of truth |
| Closest matches by the embedding model | By word overlap with the product name | It is what tells "Kashmir Willow" from "English Willow", works in German, and is cheap on every page view |
| Per-client weekly spend cap | A cap of 60 tracked products per client, plus a hard daily cap of 200 searches in total and a kill switch | 60 products at the weekly refresh is at most about $0.12 a week; the shared cache makes per-client cost attribution unclear |
| `PRICE_CHECK_PRIORITY` setting | Reuses `dataforseo_merchant_priority` | One setting for the same API |
| Country picker in onboarding | Columns `organizations.country` / `currency` (default US / USD) and a settings switch per market; no picker yet | Only the US launches first; the picker comes with the first second market |
| `GET /pricing/overview`, alerts, CSV | Not built | Phase 2 |

Settings: `COMPETITOR_PRICING_ENABLED` (true), `COMPETITOR_PRICING_MARKETS` ("US"; UK, IN and DE passed
phase 0 and are switched on by adding them), `PRICE_TRACKED_PRODUCTS_PER_ORG` (60), `PRICE_CHECKS_PER_DAY` (200).

Seen in the live check: the search phrase decides the market. The AI chose "kashmir willow cricket bat"
for the client's bat and the market came back tight (typical range $45.71 to $70.90, 40 offers);
the generic "cricket bat" in phase 0 spanned $55 to $220. Specific phrases give better comparables
but fewer offers.

## 17. Phase 2 as built (2026-10-09, local, not deployed)

What exists: migration `0065` (`price_events`), the detection rules (`app/price_events.py`, pure functions), the hourly job `evaluate_price_events` (`app/tasks/price_events.py`),
`GET /pricing/overview`, `GET /pricing/overview.csv`, `GET /pricing/events` and `POST /pricing/events/{id}/acknowledge` (`app/routers/pricing_overview.py`), the **Pricing** screen
(`apps/web/components/PricingOverview.tsx`, menu item "Pricing"), a new alert rule type on the Alert Rules screen ("the market for a product I follow changes"), and the Admin → Monitoring tile
for what price data cost (`GET /admin/jobs/price-data`, `PriceDataTile.tsx`). Tests: 21 on the rules, the job, the overview, the CSV, the events and the tile; 13 on the screens and the rule helpers;
25 deliberate breakages, all caught.

How it differs from the plan, and why (checked against the saved real responses and the existing code, not assumed):

| Plan said | Built | Why |
|---|---|---|
| Rule "the cheapest seller goes out of stock" | **"The cheapest competitor is no longer among the offers"** (`cheapest_gone`) | A Google Shopping search result carries no stock status: only title, price, currency, seller, rating and delivery text (checked on all 241 offers in the saved fixtures). "Gone from the offers" is what can be seen; it is reported as that and not as "out of stock". |
| Rule "a tracked listing disappears" (match lost) | **"The market can no longer be read"** (`market_lost`) | Following is by search phrase until the confirmed-listing flow of phase 3 exists, so there is no listing to lose. It fires when a market that had enough comparable offers now has fewer than 3. |
| Alerts in the existing alert history | Events in their own table, delivered by the client's own opted-in alert rules | The alert history is tied to an opportunity (a required column). Demand-sensing events already solve this: stored and shown in the app whatever happens, sent only through a rule `{"metric": "price_event"}` the client set up, so nobody gets email they did not ask for. |
| One alert per product per rule per week | One event per product per kind per 7 days, and one per market reading | Same meaning, kept in the data (`uq_price_events_product_kind_reading` and a 7-day cooldown) |
| Thresholds "X%" per rule | Built-in minimums of **5%** (undercut) and **10%** (typical price moved); a rule may ask for more, never less | An event below the minimum is never created, so a lower number in a rule could not fire |
| `evaluate_price_alerts` "after each batch" | Hourly, free, reading only what the weekly price checks already paid for | Simpler than hooking the poller; a change is noticed within the hour of its reading |

Rules in `app/price_events.py`: an **undercut** is the cheapest comparable offer now at least 5% below the client's price while in the previous reading it was not; **market moved** is the median moving by
10% or more; both need medium or high confidence in both readings (a thin reading never claims a change), the same currency and a previous reading to compare with (a product's first reading raises nothing).
Only a reading captured in the last 3 days can raise an event, so the first run does not announce weeks-old changes. Watchlist ideas are never followed.

The Pricing screen computes everything the product card does for all followed products in a few queries: your price, where it sits against the middle half of the offers (below, within or above the typical
range), the percentage of offers cheaper than yours, the typical price and its range, the 30-day move of the typical price, the cheapest offer and seller, the number of offers and sellers behind it and its
confidence. It sorts by the gap from the typical price (or by name or by 30-day move) and filters by position. The CSV has the same columns, a byte-order mark so Excel reads accents, and every cell is
neutralised against formulas (a seller called `=HYPERLINK(...)` is exported as text).

Still open: the confirmed-listing upgrade, rematch handling, outlier tuning from real data and the Shopify own-price sync (phase 3), and the scoring link (phase 4).
