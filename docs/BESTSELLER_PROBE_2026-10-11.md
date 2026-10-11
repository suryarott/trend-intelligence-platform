# Market-wide best sellers: probe and build, 11 October 2026

**Question:** the product's "trendy" means what sells across the market. What data source gives market-wide best sellers, and what does it cost?

## What was found

| Source | Result |
|---|---|
| DataForSEO (Merchant and Labs, Amazon) | No category best-seller list. Only a best-seller badge on each listing of a keyword search, which `docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md` already collects per client phrase |
| Apify `s-r/amazon-bestsellers` (community Actor, 2 users, no ratings) | **Works.** Amazon US Best Sellers for a department or sub-department: rank, ASIN, title, price, rating, review count; at most 60 per list. No sales numbers. $3 per 1,000 products plus $0.002 a run |
| Same Actor, Movers & Shakers | Returned nothing on every try (department code and full URL). Not usable |
| Same Actor, New Releases | Returned rows but the first matched Best Sellers #5: looked like a fallback. Not used |
| Keepa, Rainforest | Not tested: each needs an account only the owner can create. Sturdier paid alternatives if the Actor breaks |

Top-level `apparel`, `shoes`, `jewelry` and `luggage` return no rows (no directly readable tiles); sub-department codes work. Each of the 22 codes in `apps/ingestion-engine/app/connectors/amazon_bestsellers.py` was run and returned the products it names (for example `sporting-goods/3407731`, Exercise & Fitness, really is led by a fleece hoodie on Amazon).

**Spend: $0.56 in all** (Apify usage $6.574 to $7.133): the first probe $0.15, code validation about $0.31, a local end-to-end run of 3 charts x 10 products $0.10. The pricing model held: 116 products and 31 runs against $0.41 of usage.

## What was built

- Engine: `amazon_bestsellers.py` connector (22 charts, one or more per industry the app offers), daily task `run_amazon_bestsellers` at 06:00 UTC that reads only charts whose last snapshot is 6 days old; off until `AMAZON_BESTSELLERS_ENABLED=true` on the server; Admin switch `amazon_bestsellers` (seeded on); daily product budget in Redis; Apify monthly budget stop; every response archived to S3.
- API: migration 0068 `amazon_bestseller_snapshots` (public data, no row-level security), `GET /bestsellers`: the charts of the industries the client chose, each product with its place in the previous snapshot, places climbed, and "new on the chart". With one snapshot nothing is compared.
- Cost when on: 22 charts x 30 products about weekly, about $2 a week (about $9 a month).

## Limits

- Rank only: a product's rank says it sells well relative to its department, not how many it sells.
- Rising comes from comparing two weekly snapshots, so changes appear from the second snapshot on.
- Amazon US only, top 30 of each chart.
- A community Actor can break; the connector reports a chart that returns nothing as failed.
- Not built yet: showing it in the app, matching a chart product to the client's catalog, and "trendy" as a score.
