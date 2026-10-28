# India release plan (updated 2026-10-27)

## Version 1, decided 2026-10-27 (target: 6 November 2026)

The US stays market no. 1 (pitch, pricing and billing first); India is built in parallel. Owner decisions on 2026-10-27:
- **Hosting:** a second copy on today's server, with its own database (~$0 extra). AWS Mumbai later.
- **Data budget:** $100 a month for India. Apify stays on the current plan, paid as used.
- **Categories:** kurtis and ethnic wear, men's t-shirts, home décor, beauty.
- **No visual (image) trend detection** for now.
- **Social:** YouTube and Reddit focused on sellers of cheap and bulk goods.
- **Manual uploads:** one universal format for any marketplace the collectors cannot read (Meesho, Ajio, TataCliq, quick commerce).

India sources by group (the owner's four groups):

| Group | Source | How | Monthly (*estimate*) |
|---|---|---|---|
| Search intent | Google Trends + DataForSEO India keyword volumes | built; India settings | ~$5 |
| Horizontal e-commerce | Amazon.in | DataForSEO snapshots | ~$3 |
| | Flipkart category pages: **built 2026-10-28** (`collect_flipkart_listings`, 6 categories, 237 products on the first live run) | our own fetch (works, section 2) | ~$0 |
| | Flipkart search rankings | Apify (`piotrv1001/flipkart-listings-scraper`, ~$1 per 1,000 listings) | ~$15–25 |
| | Competitor prices | DataForSEO Google Shopping India | ~$2 |
| | Meesho, Ajio, TataCliq | the owner's manual uploads (all three refuse automated requests, section 7) | $0 |
| Social | **26 YouTube wholesale and reseller channels approved 2026-10-27** (`apps/api/scripts/india_youtube_creators.json`, loaded with `scripts/seed_creators.py`) through creator tracking; Instagram. Reddit skipped for version 1 (little cheap/bulk selling there) | Apify, built | ~$15–20 |
| Macro | X trending topics | later | $0 |
| Quick commerce | Blinkit, Zepto, Instamart | phase 2; manual uploads by city first | $0 |
| **Total** | | | **~$40–55 of $100** |

**Universal manual upload** (Admin → Market data upload, stored with the Flipkart and Apify rows in one marketplace snapshot table):
- **Listing snapshots** (required columns marked ✔):
  - `marketplace` ✔, `country` ✔, `captured_on` ✔
  - `page_type` ✔ (search, category, bestseller or new_arrivals), `query` ✔
  - `city`/`pincode` (quick commerce only)
  - `rank` ✔, `product_id` ✔, `title` ✔, `brand`
  - `price` ✔, `mrp`, `currency` ✔
  - `rating`, `rating_count`, `in_stock`, `badges`, `seller`
  - `url` ✔, `image_url`
- **Product details** (optional): the same identifiers plus `category_path`, `sizes_available` and `review_count`.
- One UTF-8 CSV per marketplace per capture.
- No review text, reviewer names, customer photos or anything behind a login.

**Build order to 6 November:**
1. Days 1–3: the marketplace snapshot table and Admin upload; the Flipkart collector; ₹ price bands and the currency fix.
2. Days 3–5: India source settings (DataForSEO India, Apify YouTube creators and Instagram, Apify Flipkart search).
3. Days 5–7: the India copy on the shared server.
4. Days 7–9: first manual uploads, end-to-end checks.

Shared blockers before pitching to paying clients, in any market: the production Clerk instance and pricing and billing.

The product is meant for **the United States, Canada and India**. Clients range from a small apparel store to third-party sellers on Amazon,
Flipkart and other marketplaces. This plan covers releasing in India **at the lowest running cost**, and how Canada fits after it. It builds on
`docs/NEXT_MARKETS.md` (the data audit of 2026-10-08) and the market setting built on 2026-10-17 (`MARKET=US|IN`, `infra/DEPLOY.md` "Switching the
market"). **Meesho is left out for now** (owner, 2026-10-27; why in section 7).

Everything marked *estimate* is a guess to be replaced by a measurement. Decisions marked **owner** are not made here.

## 1. Where we stand

| Area | India today |
|---|---|
| Market setting | `MARKET=IN` exists in the API, both engines and the web app (`NEXT_PUBLIC_MARKET`): Google region and language `en-IN`, location 2356, `amazon.in`, INR, Indian locale paths, Indian news feeds |
| Search demand | DataForSEO covers India for Google Ads volumes, Labs, clickstream and Amazon (`en_IN`) (free endpoints, 2026-10-17). Google Trends works for `IN`. Bing has no India data |
| Amazon.in | **Through DataForSEO** (searches and listings, `en_IN`). Reading amazon.in directly did not work (owner's test), and we do not need to |
| Flipkart | **Probed 2026-10-26, works** (section 2). Its robots.txt allows product and category pages and forbids search, reviews, sorted and filtered lists |
| Social | TikTok is banned in India and not collected. Instagram and YouTube (Apify) cover India; not run for India yet |
| Indian brand stores (D2C) | Firecrawl's competitor-store collector reads them; many run on Shopify (cheapest path). Not probed for India yet |
| Competitor prices | Google Shopping India through DataForSEO passed the 2026-10-08 check; it shows Flipkart, Myntra and brand-store offers for a phrase |
| News | Indian trade feeds configured; checked from a local machine only, not from AWS |
| Seller data | Shopify connection (works for Indian Shopify stores) and CSV upload; no Flipkart or Amazon.in report templates yet |
| Prices | INR supported; price bands (budget to luxury) have no INR ranges; a Shopify store price without a currency shows as `$` |
| Billing | **None in any market** |
| Sign-in | Production still uses a Clerk **development** instance: a blocker for every market |

## 2. Flipkart probe (2026-10-26)

Allowed pages only, robots.txt checked per link, one request every 2 s, a normal browser User-Agent, no anti-detection, no login.

| Test | Result |
|---|---|
| Category pages, direct fetch (men's t-shirts, women's kurtas) | 200, no bot wall, **40 products a page**, ~60 ₹ prices in the page |
| Product pages, direct fetch (6 pages) | 200 each; the existing parser (`store_catalog.parse_product_page`) read title, **₹ price**, stock, rating and review count with no change |
| Product pages through Firecrawl | 200, same data, 1 credit a page |
| Category page through Firecrawl | 200 but **no product links** in the returned page: category pages are direct-fetch only for now |
| Search pages | Not read: robots.txt forbids `/search?` |

The direct fetches came through a US hosting network (the owner's VPN), so Flipkart does not block hosting networks; a run from our own server
is still to be confirmed (it needs the owner's approval on the server, section 5 phase A).

## 3. The cheapest setup

| Data | Source | Monthly cost (*estimate*, pilot of ~200 client phrases) |
|---|---|---|
| Search demand | Google Trends (free) + DataForSEO India keyword volumes | ~$1–5 |
| Amazon.in: what sells for a phrase | DataForSEO Amazon (`en_IN`) weekly snapshots, the collector already built for the US | ~$3 |
| Competitor prices across stores | DataForSEO Google Shopping India | ~$2 |
| Flipkart: what is listed and popular in a category | Our own fetch of category pages (Flipkart's default order), weekly per client category | ~$0 |
| Flipkart: tracked products' price, stock, rating | Our own fetch of product pages; Firecrawl only as a fallback (1 credit a page) | ~$0 |
| Indian brand stores | The Firecrawl competitor-store collector (a share of the Hobby credits) | a share of $19 |
| Instagram / YouTube | Leave off at first; Apify later | $0 to start (~$10–20 later) |
| Sellers' own sales | CSV uploads (Flipkart and Amazon.in seller reports) and Shopify | $0 |

**Hosting** (owner):

| | Cheapest: a second copy on today's server | India server (AWS Mumbai) |
|---|---|---|
| Extra cost | ~$0 until India grows (its own database on the same database server) | ~$60–100 a month (*estimate*) |
| Data location | US region | India, simpler under India's Digital Personal Data Protection Act |
| Speed for Indian users | Fine for a dashboard | Faster |

The owner plans to host in India. A pilot can start on the shared server and move to Mumbai before charging clients, or start in Mumbai directly.

**Expected India running cost at pilot scale: ~$10–15 a month** on the shared server, or ~$70–115 with a Mumbai server.

## 4. What changes for Indian sellers (product fit)

1. **A Flipkart collector**, built like the competitor-store collector:
   - Direct fetch first, Firecrawl as a fallback for product pages.
   - robots.txt checked, one request every 2 s, short facts only.
   - **Category snapshots** (rank, title, price, rating count) for each client's categories, weekly, in a table like `amazon_listing_snapshots` with a marketplace column.
   - **Tracked product pages** for price, stock and rating changes, feeding the existing price events.
2. **Seller report imports**: CSV templates for Flipkart and Amazon.in seller reports, mapped into the existing sales import, so a third-party seller gets forecasts, stock warnings and a buy list without an API integration.
3. **Prices**:
   - INR ranges for the price bands, per market.
   - A store price without a currency takes the market's currency (fixes `$` on Shopify prices; protects the US pages too).
   - Prices shown as listed (GST included).
4. **Language and categories**: Indian searches mix Hindi and English ("kurti for women", "saree under 1000"). Check the query sets, the relevance filter and the AI prompts on such phrases. Add Indian categories (ethnic wear, festive gifting, home textiles).
5. **Seasonality**: the festive season (Navratri, Diwali, weddings) and the marketplace sales (Amazon Great Indian Festival, Flipkart Big Billion Days) drive demand. The demand model learns seasons from Google's history; a festive calendar in the weekly digest is optional.
6. **Competitor stores**: approve Indian brand stores, and split the Firecrawl credits between the US and India (for example 2,500 a month each) or give India its own plan.

## 5. Phases (each ends with an exit check)

| Phase | What | Exit check | *Estimate* |
|---|---|---|---|
| **A. Probe** | Flipkart from our server (owner approves the server run); DataForSEO Amazon.in and Google Shopping India on real Indian phrases; Google Trends India; the Indian news feeds from AWS; Firecrawl on ~10 Indian brand stores | A report per source (works, cost, gaps). About $2–5 of DataForSEO and 20–40 Firecrawl credits | 3–5 days |
| **B. India fit** | The Flipkart collector; Flipkart and Amazon.in seller CSV templates; INR price bands and the currency fix; Indian categories and the mixed-language check | Tests pass; a local `MARKET=IN` stack shows Indian trends, ₹ prices, Flipkart category snapshots and a forecast from a seller CSV | 2 weeks |
| **C. India environment** | A second copy (shared server or AWS Mumbai), `MARKET=IN` everywhere, an India Vercel project and domain, the production Clerk instance, India budgets | Deploy green, health checks, each collector's first run in Admin → Monitoring | 3–5 days |
| **D. Pilot** | 3–5 Indian sellers: a D2C apparel brand on Shopify, an Amazon.in seller, a Flipkart seller | `docs/PILOT_PLAN.md` metrics (weekly use, trends acted on, accuracy record) and interviews | 4–6 weeks |
| **E. Go or no-go** | Pricing, billing, support hours (IST) | Owner decision | — |

Billing and the production Clerk instance block charging in any market: do them once for all markets in phase C.

## 6. Canada (after India)

DataForSEO covers Canada for Amazon and Google, Google Trends covers it, TikTok is allowed, and Amazon.ca and Shopify are the main platforms; CAD prices
and French for Quebec. US and Canadian sellers overlap heavily (Amazon's North America account sells in both), so Canada is the moment to add a market
column through the data, so one account can cover several markets (*estimate* 3–4 weeks), instead of a third deployment.

## 7. Left out for now: Meesho (owner, 2026-10-27)

Meesho refused every plain request, whatever the network: a US hosting network (403), a US home connection (403), Firecrawl's network with an Indian
location (blocked), and **AWS Mumbai (403, checked from CloudShell)**. Its robots.txt (read once through Firecrawl) also forbids search and
category pages. It admits only real browsers, so reading it would mean getting past its bot protection, which we do not build. Routes if it comes
back: Meesho sellers' own supplier-panel reports (CSV), or a data partnership with Meesho.

**Ajio and TataCliq (probed 2026-10-27):** both answer 403 to a plain request. Through Firecrawl's normal fetch with an Indian location, Ajio's robots.txt was
readable (it disallows search, account, cart and pincode pages) but its category page was blocked on every engine. TataCliq was blocked even for robots.txt.
Same group as Meesho: covered by the owner's manual uploads (version 1 section).

## 8. Risks

1. **Flipkart from our server is unconfirmed** (the probe ran through a hosting network, which is a good sign). Fallback: Firecrawl for product pages.
2. **Flipkart's terms** likely forbid automated reading even where robots.txt allows a page; the exposure is the operator's (`docs/DATA_ACQUISITION_TIERS.md`). **Owner** decision.
3. **Mixed Hindi-English searches** could weaken the relevance filter and trend grouping, tuned on US English. Phase B measures it.
4. **Price sensitivity**: Indian sellers pay less, while the data cost per client is about the same as in the US.
5. **Two deployments double operations** until the market column exists.

## 9. Owner decisions

1. Hosting for the pilot: the shared server (cheapest) or AWS Mumbai from the start.
2. Reading Flipkart product and category pages despite its terms (search pages stay off: robots.txt forbids them).
3. Approval to run the Flipkart probe from our server.
4. Pilot categories and the first 3–5 Indian sellers.
5. Indian pricing, the payment gateway, GST registration, and legal review of the privacy terms.
6. India budgets: DataForSEO, Firecrawl (split or separate plan), Apify later.
7. When Canada starts, and building the market column then.
