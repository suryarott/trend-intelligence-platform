# Viral and impulse-buy products: probe, 7 October 2026

**Question:** the Apify probe (`docs/APIFY_PROBE_2026-10.md`) showed the TikTok trending-hashtag feed is category mood only, so how else could the platform show products that are taking off or that impulse buyers could buy? Two cheap routes were tested against live data before building anything.

**Total spend: $0.094** (Amazon through DataForSEO $0.039 for 13 searches; Google Trends through DataForSEO $0.055 for 5 searches). Scripts are one-off (not in the repo); raw output stayed in the scratch folder.

## Route 1: Amazon search results with "bought in the past month" (DataForSEO Merchant API)

13 Amazon US searches, about 50 listings each, $0.003 a search (depth 50, normal priority, about 1 minute).

| What was measured | Result |
|---|---|
| Listings returned | 53 to 77 raw rows a search; 610 listings over the 13 searches after removing repeats of the same ASIN inside each search (sponsored and variation rows repeat), so de-duplicate by ASIN |
| Listings with `bought_past_month` | **556 of 610 (91%)**; 22 of 48 for the "tiktok made me buy it" search, 33 of 46 for "hiking shorts", 43 to 51 of the others |
| Precision of the number | Rounded: steps of 100 under 1,000, of 1,000 under 10,000, then 10,000, 20,000, 50,000, 100,000 |
| Other fields | price, rating and review count, `is_best_seller`, `is_amazon_choice`, rank, title, ASIN, delivery |
| "Selling fast, few reviews" (1,000+ bought a month and under 1,000 reviews) | Found in 10 of 13 searches. Resistance bands 10 of 43 listings, wireless charging stand 8, dog bed 5, pour-over dripper 4, yoga mat 2, laptop stand 2. Examples: a 5-level resistance band set, 10,000 bought, 552 reviews, $6.39; an orthopedic dog bed, 2,000 bought, 620 reviews, $27.99 |
| Shopping-framed searches ("tiktok made me buy it", "viral gadgets", "amazon finds") | **Not useful for discovery.** They return established products (25,000 to 97,000 reviews: collagen masks, Amazon Basics wipes, a vegetable chopper), not new ones. Search the client's own phrases instead |

**What this does and does not show.** It shows the data exists, is almost always filled in, is cheap, and separates fast-selling listings with few reviews inside a client's own category. It does **not** yet show that "few reviews and many sales" means new or viral: reviews lag, some sellers push reviews, and the search gives no launch date. Whether the same listings stay on top from week to week, and how `bought_past_month` moves, needs a second snapshot (the same 13 searches again, $0.04, after a few days).

**Limits known now:** US only for this API location list (no UK), top ~50 of a search only, rounded counts, variations merged under one ASIN, and Amazon US prices are a different set from Google Shopping (which has no US Amazon).

## Route 2: Google rising searches under shopping-style seeds (DataForSEO Google Trends)

Five seeds, United States, past 90 days, $0.011 each.

| Seed | Rising searches returned |
|---|---|
| tiktok made me buy it | aliexpress (+507,000%), pagepilot ai, page pilot |
| amazon finds | aldi finds under 20 dollars, inexpensive amazon kitchen finds, amazon finds under $5, amazon careers, cool amazon finds |
| viral products | viral skin care products, new york times, viral marketing strategies, cybersecurity news |
| tiktok shop | "why did my tiktok shop disappear", shopify login, "does tiktok shop take afterpay", coupons |
| trending gadgets | trending costco kitchen gadgets, minimalist lifestyle trend, ai video generator, ai agents, social commerce |

**Result: no product names.** What rises is retailers, how-to questions, marketing and news topics. This route does **not** work as framed and is dropped. (The rising searches under a client's own product phrases are useful, and are what the Discover page shows.)

## Decision to take

- Build on Route 1 only: a weekly "fast sellers on Amazon" read per client phrase (about 40 phrases x $0.003 = $0.12 a week, about $0.50 a month), shown as evidence with its rounding and its limits, and with week-over-week change added once two snapshots exist.
- Before building, repeat the 13 searches after a few days ($0.04) to see how stable the lists are and whether `bought_past_month` moves.
- Not yet tried: TikTok shopping hashtags read by hashtag only (about $0.50 for 100 videos). The probe above makes it lower priority: Route 2 shows shopping-framed queries drift to generic content.

## What was built from this (same day)

- Amazon snapshots: `app/connectors/amazon_products.py` and the daily `run_amazon_snapshots` task in the ingestion engine, table `amazon_listing_snapshots` (migration 0061), an Admin switch `amazon_snapshots`, and "Selling fast on Amazon US" under each phrase on the Discover page (`app/fast_sellers.py`: listings that sell at least as much as the median listing of the search, ranked by sales per review, top 3). Off until `AMAZON_SNAPSHOTS_ENABLED=true` on the server. Details and tests: `docs/FEATURE_REGISTER.md`.
- Repeat probe: scheduled for 2026-10-11 (the same 13 searches, about $0.04, compared with `apps/api/scripts/amazon_probe_baseline_2026-10-07.json` using `apps/api/scripts/amazon_probe.py`); it appends its findings below this section.
- Other ways to measure virality, with the numbers: `docs/THRESHOLD_EVIDENCE.md` section 3b.

