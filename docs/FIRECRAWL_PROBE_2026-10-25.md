# Firecrawl Cloud probe, 2026-10-25 (phase 0)

Can a Firecrawl Cloud collector on the Hobby plan read competitor stores' public product pages well enough for the platform?
Every number below comes from runs on 2026-10-25 against the Hobby account. No production code was written. The probe scripts
and per-page results stayed in the session's scratch folder; only this summary is kept.

**Verdict: go.** All 7 stores that serve Shopify's `/products.json` gave price and availability for every product on the page
(100%, gate 80%). Of the other 13 stores, 9 gave price and availability on their product pages (69%, gate 50%). That was with
`proxy: "basic"` and no LLM.

## Spend

| | Credits |
|---|---|
| Account before the probe | 6,125 remaining (`planCredits` 5,000; the extra 1,125 looks like a sign-up bonus) |
| One-store dry run (Allbirds, incl. one batch) | 8 |
| 20-store run | 99 |
| Follow-up (re-map 4 stores, 8 pages, 1 stealth try) | 13 |
| **Total** | **120** of the 500 allowed (6,005 remaining) |

`GET /v2/team/credit-usage` reports the billing period as 2026-10-25 to **2027-10-25**. Check in the Firecrawl dashboard
whether the plan is billed yearly and whether the 5,000 credits refill monthly. The budgets below assume they refill monthly.

## Measured costs

| Call | Credits | How measured |
|---|---|---|
| Scrape one page (`formats: ["rawHtml"]`, `proxy: "basic"`) | **1** | `metadata.creditsUsed` on every single scrape (about 90), matching the account balance change |
| `/products.json?limit=250` page | **1** for up to 250 products | same; 6 stores returned a full 250, Wild One 57 |
| `/v2/map` (up to 5,000 links) | **1** | per-store balance change (the answer has no `creditsUsed`) |
| Batch scrape, 3 pages, `maxConcurrency: 1` | **3** (1 a page) | `creditsUsed` on the batch, twice |
| `proxy: "auto"` on a page basic could read | 1 | stayed on basic (`proxyUsed: basic`) |
| `proxy: "auto"` on a blocked page (Hoka, 403) | **1**, still blocked | escalated to `proxyUsed: stealth`, `creditsUsed: 1`. A *successful* stealth read was not seen, so its cost (a third party says 5) is still unmeasured |

Time per product page: median 4.0 s, range 2.1 to 15.9 s (55 pages). `/products.json`: 1.5 s for 250 products.

## Per store

robots.txt: fetched directly from a local machine (free) or, where that was refused, through Firecrawl (1 credit). For the
`*` user agent, **all 20 allow** `/products.json` and their product pages. None names Firecrawl's crawler. None sets a crawl delay.

| Store | Industry | Platform (measured) | robots.txt | products.json | map links (product-like) | Product pages with price / availability | Notes |
|---|---|---|---|---|---|---|---|
| allbirds.com | footwear | Shopify | allows | 200, 250 | 2,573 (695) | 3/3 · 3/3 | JSON-LD |
| gymshark.com | apparel | Shopify | allows | 200, 250 | 76 (25) | 3/3 · 3/3 | map finds few; products.json is the way |
| brooklinen.com | home | Shopify | allows | 200, 250 | 610 (272) | 2/3 · 2/3 | the miss was a content page under /products/; pages slow (12 s) |
| fellowproducts.com | home | Shopify | allows | 200, 250 | 1,284 (317) | 3/3 · 3/3 | |
| ridge.com | tech accessories | Shopify | allows | 200, 250 | 2,840 (1,302) | 3/3 · 3/3 | |
| mous.co | tech accessories | Shopify | allows | 200, 250 | 1,180 (416) | 3/3 · 3/3 | |
| wildone.com | pet supplies | Shopify | allows | 200, 57 | 371 (53) | 3/3 · 3/3 | whole catalogue in one call |
| bombas.com | apparel | Shopify storefront, products.json off (404) | allows (via Firecrawl; 429 direct) | 404 | 1,542 (1,135) | 3/3 · 3/3 | read as generic |
| ruggable.com | home | Shopify storefront, products.json off | allows | 404 | 4,802 (4,461) | 3/3 · 3/3 | read as generic |
| nomadgoods.com | tech accessories | Shopify storefront, products.json off | allows | 404 | 729 (521) | 3/3 · 3/3 | read as generic |
| www.rei.com | outdoor | generic | allows | bot page | 4,941 (4,603) | 3/3 · 3/3 | product pages fine |
| www.petco.com | pet supplies | generic | allows (via Firecrawl; 403 direct) | 404 | 918 (694) | 3/3 · 3/3 | |
| www.bhphotovideo.com | electronics | generic | allows | 404 | 4,436 (2,293) | 2/3 · 2/3 | the miss was a category page |
| www.ikea.com | home | generic | allows (via Firecrawl) | 404 | 4,836 (3,231) | 3/3 · 3/3 | **map mixes countries**: two pages were Finnish (prices 419000, 949); filter to `/us/en/` and read `priceCurrency` |
| www.on.com | footwear (named competitor) | generic, JS-heavy | allows | 200, not Shopify JSON | 4,890 (3,908) | 3/3 · 3/3 | one price of 1329 from another locale: same locale filter needed |
| shop.lululemon.com | apparel | generic, JS-heavy | allows | 404 | 4,663 (2,487) | 3/3 · 3/3 | |
| www.nike.com | footwear | generic, JS-heavy | allows | 404 | 4,940 (312 under `/t/`) | 2/2 · 0/2 | JSON-LD has price, no availability |
| www.backcountry.com | outdoor | generic | allows (via Firecrawl; 202 direct) | bot page | 227 (no pattern) | 1/1 · 0/1 (follow-up) | product URLs have no marker (`/brand-product-name`) |
| www.crutchfield.com | electronics | generic | allows | 404 | 5,000 (2,992 under `/p_…/`) | 0/2 · 0/2 | pages load (200) but carry no JSON-LD or OpenGraph price: needs another parser or the LLM path |
| www.hoka.com | footwear (named competitor) | generic | allows | 410 | 4,998 (251 `…/1234567.html`) | 0/2 · 0/2 | **blocked**: 403 bot page with basic, still 403 with stealth. Drop it (rule 5) |

## What this means for the collector (phase 1)

- **Shopify first.** One credit returns up to 250 products with price, compare-at price and availability per variant, and every
  store's robots.txt allowed it. Three Shopify storefronts turn `/products.json` off; detect that (404) and fall back to
  generic.
- **Product-URL patterns differ per site.** The general pattern (`/products/`, `/p/`, `/product/`) found product links on 15
  stores. Hoka, Nike and Crutchfield needed their own (`/1234567.html`, `/t/`, `/p_…/`), and Backcountry has none. Phase 1 needs
  a per-target `product_url_pattern`, or an admin entering it at approval, plus the sitemap's product file where one exists.
- **Filter to the market's locale and read the currency.** Maps of international sites (IKEA, On) return other countries' pages.
  Keep URLs for the server's market (`/us/`, `/en-us/`) and store `priceCurrency`. Drop a reading in a currency that isn't the
  market's.
- **JSON-LD covers almost everything.** All 49 of the 56 product pages that gave a price did it through JSON-LD; OpenGraph and
  microdata were never needed. Availability is missing on Nike and Backcountry: store it as unknown rather than guessing.
- **Batch spacing is not observable.** Batch answers carry no per-page fetch time: the `scrapeId`s are UUIDv7s created at queue
  time, all with the same timestamp. Three pages took 29 to 56 s at `maxConcurrency: 1`, which suggests one at a time, but it
  proves nothing about a 2 s gap. To keep rule 3 by construction, phase 1 should send one domain's URLs as single scrapes (or
  batches of one) at least 2 s apart, as this probe did.
- **The anti-bot proxy is not a fix to count on.** The one site that blocked basic (Hoka) also blocked stealth. Keep
  `allow_stealth` off by default, as planned.

## Projection for the Hobby plan (4,500 credits a month for the collector, 500 reserve)

Measured: 1 credit per page, per products.json page and per map. Store sizes beyond the first 250 products were not read, so
catalogue sizes are **estimates**.

| Store type | Per read | Read every 6–7 days (≈4.3 a month) | Read every 14 days (≈2.2 a month) |
|---|---|---|---|
| Shopify, 1,000 products (estimate) | 4 products.json pages + robots.txt + 1 collection page = **6** | 26 a month | 13 a month |
| Generic, capped at 100 product pages | 1 map + 100 pages + robots.txt = **102** | 439 a month | 224 a month |

Examples that fit in 4,500 a month:

- 30 Shopify stores weekly (780) + 8 generic stores weekly (3,512) = **4,292**.
- 30 Shopify stores weekly (780) + 16 generic stores every 14 days (3,584) = **4,364**.
- 60 Shopify stores weekly (1,560) + 13 generic stores every 14 days (2,912) = **4,472**.

Hobby is enough for the pilot. Standard ($99, 100,000 credits) is only worth it once the month budget stops runs, as the plan's
phase 3 rule says.

## Go / no-go

| Gate | Needed | Measured | |
|---|---|---|---|
| Shopify stores giving price and availability (basic proxy, no LLM) | ≥ 80% | 7 of 7 (100%) through products.json | pass |
| Other stores giving price and availability | ≥ 50% | 9 of 13 (69%) | pass |
| Credits spent | ≤ 500 | 120 | pass |

**Go for phase 1**, with the changes above: per-target product URL pattern, locale filter, currency check, and single scrapes
2 s apart per domain.

Not measured, and how to measure it: the cost of a successful stealth read (needs a site that stealth gets through); full
catalogue sizes (page products.json to the end on two stores, about 10 credits); whether Firecrawl's `maxAge` cache makes a
repeat read free (scrape the same URL twice within the cache window and compare `creditsUsed`).
