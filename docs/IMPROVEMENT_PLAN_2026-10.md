# Improvement plan, October 2026

> **Status 2026-10-25:** items 1 to 4 are built and live (supplier on the buy list, migration 0082; Amazon rank of the client's own
> listings, `app/rank_tracking.py`; the pooled accuracy record, `app/routers/admin_pilot_metrics.py`; the menu in groups, 12 entries,
> `apps/web/lib/nav.ts`). Item 5: Best Sellers is on and `INGESTION_QUERY_CATEGORIES` is set; 46 live trends on production. Items 6 and 7
> are not started. The "Today" sections below describe 2026-10-21.

This plan comes from a comparison with Helium 10 on 2026-10-20. Each item lists what exists today (checked in the code on
2026-10-21), what to build, which files change, when it counts as done, what it costs, and what the owner has to decide.

## Where we stand against Helium 10

Helium 10 serves Amazon sellers, plus Walmart and TikTok Shop. Most of its tools look back over the last 30 days or year:
- product research
- keyword research
- a listing writer
- Amazon ads
- profit tracking
- a Chrome extension

We serve brands and stores on any channel and look forward: what will sell, and what to order this Monday. Our evidence is
Google search, social posts, news, Amazon search and Google Shopping prices, plus the client's own sales. Our outcome ledger
checks our own forecasts against what actually sold. Helium 10 publishes nothing like that.

So we sit next to Helium 10, not against it. Copying its Amazon tools is a race we would lose.

## Order of work

| # | Item | Size | Paid data | Waiting on the owner |
|---|---|---|---|---|
| 1 | [Weekly buy list as the core loop](#1-weekly-buy-list-as-the-core-loop) | M (3–4 days) | none | where the supplier comes from |
| 2 | [Rank tracking for the client's own listings](#2-rank-tracking-for-the-clients-own-listings) | M (3 days) | Amazon $0; Google about $0.0006 a keyword | yes/no on the Google half |
| 3 | [Accuracy record as proof](#3-accuracy-record-as-proof) | S (2 days), but the data needs ~8 weeks | none | wording, and when to show it |
| 4 | [Fewer, clearer pages](#4-fewer-clearer-pages) | S–M (2–3 days) | none | which pages merge |
| 5 | [Enough trends to be convincing](#5-enough-trends-to-be-convincing) | S (config) | ~$2/week if Best Sellers is on | pilot categories |
| 6 | [Amazon seller sales import](#6-amazon-seller-sales-import) | L (1–2 weeks after Amazon approves) | none | developer registration |
| 7 | [Positioning: next to Helium 10](#7-positioning-next-to-helium-10) | S (copy) | none | the wording |

Items 1, 2 and 4 can start now. Item 3 needs data that only builds up week by week. Item 6 waits on Amazon. Items 5 and 7
are mostly owner decisions.

---

## 1. Weekly buy list as the core loop

**Why.** A client who opens the Monday email and places orders from it comes back every week. That habit is what makes the
product hard to drop.

**Today**
- The Buy List page shows each order: quantity, order-by date, urgency and a reason. Minimum order quantity, lead time and
  safety stock are already built in (`app/tasks/purchase_recommendation.py`).
- `GET /buy-list/export.csv` exports every order as one file (`app/routers/forecasting.py`).
- The Monday email opens with up to 10 orders due this week (dc44493, `app/tasks/reports.py`).
- There is no supplier field anywhere, so a client can't send each supplier its own order.

**Build**
1. Migration: a nullable `supplier` column on `product_inventory`.
2. Fill it from a `supplier` column in the catalog import (`app/catalog_fields.py`), and let it be edited on the product page.
3. `GET /buy-list/export.csv?supplier=<name>` gives one supplier's order, and the CSV gets a supplier column. The Buy List page
   groups orders by supplier, with a download button per group.
4. Monday email: one line per supplier ("Acme: 4 orders, 1,250 units"), linked to `/buy-list?supplier=…`.

**Files:** `apps/api/app/models.py` plus a new migration, `apps/api/app/catalog_fields.py`, `apps/api/app/routers/forecasting.py`,
`apps/api/app/tasks/reports.py`, `apps/web/components/BuyList.tsx`, `apps/web/app/buy-list/page.tsx`, and the product page form.

**Done when**
- Importing a catalog with a supplier column, then downloading per supplier, gives one CSV per supplier holding only that
  supplier's orders.
- Products with no supplier fall into an "No supplier set" group.
- Tests cover the import, the filter and the email lines.

**Decision for the owner:** supplier from the catalog file only, or also typed by hand on the product page? Recommendation:
both, since it's the same column.

---

## 2. Rank tracking for the client's own listings

**Why.** Keyword rank tracking is the Helium 10 feature sellers use most. Most of the data for it is already collected.

**Today**
- Every day `amazon_listing_snapshots` stores the Amazon search results for each client phrase, with `rank` and `asin`.
- The Deals page already treats a product's `external_id` or `sku` as its ASIN (`app/routers/deals.py`).
- Nothing shows the client where their own listing ranks.
- Organisations have no website-domain field, so Google rank can't be matched to the client.

**Build**
1. **Amazon rank, free.** For each product whose `external_id` or `sku` is an ASIN, read its rank under each of its phrases from
   the existing snapshots. Show today's rank and the change over 4 weeks. "Not in the top ~50" when absent: say that, never 0.
2. **Google rank, optional and paid.** Add a `website_domain` field on the organisation (onboarding and settings). Each week,
   look up the client's phrases with DataForSEO's Google organic search and record the best position of a page on that
   domain. Cap it per organisation and per day, like the price checks.
3. A "Your rank" column on the Keywords page (Amazon, and Google when set), plus a short "rank moved" section in the Monday
   email when a rank changes by 5 or more places.

**Files:** a new `apps/api/app/rank_tracking.py` (pure reads for Amazon), `apps/api/app/routers/keywords.py`,
`apps/web/components/KeywordsReport.tsx`; for Google, a migration, a task in the forecasting engine and a quota setting.

**Done when**
- A product with an ASIN that appears in a snapshot shows its rank and its 4-week change.
- A product absent from the snapshots shows "not in the top results".
- The Google half stays off until the domain is set and its switch is on.

**Cost.** Amazon $0. Google: DataForSEO's standard queue is about $0.0006 a keyword (verify on the pricing page before
building), so 60 phrases a week is about $0.04.

**Decision for the owner:** build the Google half now, or the Amazon half only?

---

## 3. Accuracy record as proof

**Why.** A claim like "our orders were within 20% of what you needed in X% of weeks" is something no competitor shows. It turns
the outcome ledger into a sales asset.

**Today**
- Every Monday the recommendations are saved and later scored (`app/outcome_ledger.py`, `app/outcomes.py`, with a 20%
  tolerance).
- Clients see their own results through `GET /outcomes/scorecard` and the Buy List scorecard tab.
- Nothing pools the results across clients. Scoring only starts once a period is over and sales data covers it, so the first
  meaningful figures arrive about 8 weeks after the ledger went live on 2026-10-06, around early December 2026.

**Build**
1. Admin → Pilot metrics: a pooled, anonymous figure across active clients. Share of recommendations "right-sized", share
   "too little", and forecast miss against a plain 4-week average. Show the counts behind each share.
2. Hide the figure until there are at least 8 scored weeks and 30 scored recommendations; until then, show "not enough data
   yet". A share computed from a handful of orders proves nothing.
3. Monday email: one line on the client's own record once they qualify ("Last 8 weeks: 11 of 14 orders about right").

**Files:** `apps/api/app/routers/admin_pilot_metrics.py`, `apps/web/app/admin/pilot-metrics/page.tsx`, `apps/api/app/tasks/reports.py`.

**Done when**
- The pooled figure matches a hand count on test data.
- Below the minimums the page says "not enough data yet".
- No client name or product appears in the pooled view.

**Decision for the owner:** the exact public wording, and whether to show it on the website once the numbers are real.

---

## 4. Fewer, clearer pages

**Why.** The most common complaint about Helium 10 is that 30+ tools take too long to learn. Simplicity is our advantage, but
the client menu already has 15 entries (`apps/web/lib/nav.ts`):

Dashboard, Trends, Relevant trends, Research, Keywords, Discover, News, Catalog, Sales, Pricing, Deals, Opportunities,
Buy List, Alerts, Reports.

**Build (proposal, for the owner to confirm):** group the menu into 4 headings with no more than 10 entries.
- **This week:** Dashboard, Buy List, Opportunities, Alerts
- **Market:** Trends (with Relevant and Research as tabs), Discover (with News as a tab), Keywords
- **Your business:** Catalog, Sales, Pricing (with Deals as a tab)
- **Reports**

Keep the old URLs working with redirects, so links in old emails don't break.

**Files:** `apps/web/lib/nav.ts`, the merged pages' tab components, and redirects in `apps/web/next.config.*`.

**Done when**
- Every old URL lands on the right tab.
- Menu tests are updated.
- No feature is lost; it's only regrouped.

**Decision for the owner:** confirm or change the grouping.

---

## 5. Enough trends to be convincing

**Why.** The trend pages persuade only when they're full. Pilot metrics were unmeasurable with 3 trends
(`docs/PILOT_PLAN.md`).

**Today**
- The fixed search lists are the "generic" set (`INGESTION_QUERY_CATEGORIES`, `apps/ingestion-engine/app/query_sets.py`).
- The Best Sellers collector is built but switched off (about $2 a week when on).
- The paid social pull only searches what clients sell.

**Build:** mostly settings.
1. The owner picks the pilot categories, and `INGESTION_QUERY_CATEGORIES` gets set on the server.
2. Optionally switch on `AMAZON_BESTSELLERS_ENABLED`.
3. Two weeks later, check the trend count and the share of trends with signals from more than one source in Admin → Trends.

**Done when:** the pilot clients' categories show at least 20 live trends, each backed by at least 2 source types.

**Decision for the owner:** pilot categories and brands (already on the open-items list), and whether to switch on Best Sellers.

---

## 6. Amazon seller sales import

**Why.** Helium 10's customers sell on Amazon. With their own Amazon sales, the buy list and forecasts work for them as well as
they do for Shopify stores, and we stop being "Shopify only".

**Today:** Shopify orders come in (`app/connectors/shopify_app.py`, `app/tasks/shopify_sync.py`). There's no Amazon connection.

**Build**
1. **Owner:** register as an Amazon Selling Partner API developer in Seller Central, and apply for an app with the Reports
   role. Approval can take weeks.
2. Login with Amazon (OAuth) connect flow, like the Shopify one, with tokens stored encrypted the same way (`app/crypto.py`).
3. Daily import of the Sales and Traffic report (units per ASIN per day) into `sales_history`, in the same shape as the Shopify
   sync. No order or buyer details: Amazon treats buyer data as restricted, and we don't need it.

**Files:** new `apps/api/app/connectors/amazon_sp.py` and `apps/api/app/tasks/amazon_sync.py`, a migration for the
integration row, `apps/web/app/integrations/` (a connect button).

**Done when:** a connected test seller account's daily units per ASIN appear in Sales, and its products get forecasts and
buy-list rows.

**Decision for the owner:** start the developer registration (only the owner can do it).

---

## 7. Positioning: next to Helium 10

**Why.** "Keep Helium 10, add us" is an easier yes than "switch".

**Build:** copy only.
- Sign-up page
- onboarding intro
- the pitch deck

Suggested line: "Helium 10 shows how your Amazon listings are doing. We show what to stock next, on every channel, and prove how
often we're right." Avoid claims about Helium 10's prices or limits. Most 2026 reports of their price rise and cut-back plans
come from blogs, some written by competitors.

**Decision for the owner:** the wording.

---

## Not doing

| Idea | Why not |
|---|---|
| Listing writer, Amazon ad management, Chrome extension | Helium 10's home ground; years of work to match |
| Free Instagram wrapper (instagram-api-free) | Needs an Instagram login (breaks rules 1 and 4 in `DATA_ACQUISITION_TIERS.md`); unvetted single-commit fork |
| TikTok-Api | Every call bot-blocked in the 2026-10-18 test; TikTok stays on Apify |

## Sources for the comparison

- Helium 10 pricing 2026 ([SellerSprite, a competitor](https://www.sellersprite.ai/blog/helium-10-pricing-2026-guide), [Capterra](https://www.capterra.com/p/193503/Helium10/pricing/))
- Platinum plan cuts ([EcomCrew](https://www.ecomcrew.com/helium-10-cuts-platinum-plan-entitlements-sellers-push-back/))
- Reviews and complaints ([Capterra](https://www.capterra.com/p/193503/Helium10/reviews/?page=3), [rfp.wiki](https://rfp.wiki/retail-ecommerce/online-marketplace-optimization-tools/helium-10))
- Helium 10 inventory forecasting ([Helium 10 blog](https://www.helium10.com/blog/how-ai-inventory-forecasting-prevents-stockouts-and-overstock-across-marketplaces/), [knowledge base](https://kb.helium10.com/hc/en-us/sections/1260801276029-Inventory-Management))
