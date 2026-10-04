# Competitor pricing: Phase 0 result (data check)

Run 2026-10-04. Plan: [COMPETITOR_PRICING_PLAN.md](COMPETITOR_PRICING_PLAN.md). Total spend: **$0.095** (45 paid searches).

## Verdict

**The gate is passed in all four markets.** Every one of the 40 product-and-market searches returned
40 to 61 priced offers, with seller names, in the right currency. The plan's rule was "if under half
the products in the US get useful data, stop". The US got 10 of 10. The UK, India and Germany also got
10 of 10, so none of them needs to stay switched off for data reasons.

But the check changed **how the comparison should be built** (three changes below). Better to learn
that for 9 cents than after 13 days of building.

## What was run

- 10 products: cricket bat, badminton racket, running shoes, yoga mat, whey protein, wireless earbuds,
  camping tent, insulated water bottle, trekking poles, hiking backpack. (The two real client products
  are the first two.)
- 4 markets: United States, United Kingdom, India, Germany. Germany was searched in German
  ("Cricketschläger", "Laufschuhe Herren", "Yogamatte" and so on), as a German client's products would be.
- Google Shopping through DataForSEO, 20 results requested per search, normal priority. 40 searches at
  $0.002 each = **$0.080**.
- DataForSEO's Amazon data, 5 searches (India x3, US, Germany) at $0.003 each = **$0.015**.
- Each offer was also scored against the client's product name with the platform's own embedding model,
  to test the "similarity filter" idea from the plan.

## Results by market

| Market | Offers per search (min / typical / max) | Different sellers per search | Currency | Share of offers kept by the old outlier rule / the new one |
|---|---|---|---|---|
| United States | 47 / 54 / 61 | 23 / 31 / 36 | USD | 71% / 92% |
| United Kingdom | 40 / 46 / 50 | 13 / 18 / 23 | GBP | 77% / 96% |
| India | 44 / 46 / 51 | 10 / 14 / 28 | INR | 75% / 87% |
| Germany | 40 / 42 / 55 | 11 / 22 / 37 | EUR | 79% / 92% |

Sellers seen: 214 different sellers in the US, 111 in the UK, 89 in India, 175 in Germany (across the 10
searches each). Biggest in the US: Walmart, DICK'S Sporting Goods, Target, REI, Best Buy. In the UK:
Amazon.co.uk, Decathlon, Sports Direct. In India: Amazon.in, Flipkart, Decathlon, Myntra, Meesho. In
Germany: Amazon.de, Decathlon, Kaufland, MediaMarkt, OTTO.

The real client product "Premium Kashmir Willow Cricket Bat" appears in the US results at $65.39 (A2
Cricket), with a title match of 1.00. So matching a real client product against the market works.

## What the data changed (three design changes)

**1. A search gives about 50 offers, not 20.** The plan assumed up to 20. With around 50 priced offers
and 30 sellers per product, the market view is rich enough for most products, so the plan no longer
depends on the client confirming an exact listing.

**2. Drop the title-similarity filter as a gate.** The plan said to keep only offers whose title is close
to the client's product. The real data says no: the offers with the lowest similarity are good
comparables with brand-led titles ("Gray Nicolls Indoor 100 Bat", "Apple AirPods Pro 3", "Yonex Astrox
99 Game"). A filter would delete them. It would also barely catch a bad match: the only accessory seen
("Carbon Fiber Pole Replacement Sections") scores 0.69, the same as good ones. The search phrase already
does the relevance work. Similarity is kept only to **rank** the "closest matches", not to exclude.

**3. Replace the 40% to 250% outlier rule.** It threw away real premium products, for example the $145
to $295 Yonex rackets (the US badminton search kept 16 of 49 offers). The new rule drops only prices
below 25% or above 400% of the median, which keeps 87% to 96% of offers. A few accessories still slip
through, which is why the comparison uses the 25th to 75th percentile band and the median, not the
average.

## An honest limit of any market median

Within one product, the middle half of the market is wide: the 75th percentile is typically **2.3 to 3
times** the 25th (US typical 3.0, UK 2.7, India 2.5, Germany 2.3). A market mixes budget and premium. So
"you are 18% above the median" can be misleading on its own. The screen therefore needs three things
together:

1. **Where you sit as a percentile** ("cheaper than 62% of 48 offers"), not only the gap to the median.
2. **The price band** (25th to 75th percentile) with the full range shown.
3. **Closest matches**: the five most similar offers with their prices and sellers, so the client can see
   the products that really compete with theirs.

Wording stays "similar products on Google Shopping", not "your competitors".

## Amazon (Decision 5 is now answered with data)

- Google Shopping **already contains Amazon in the UK (Amazon.co.uk, 105 offers), India (Amazon.in 145,
  Flipkart 84) and Germany (Amazon.de 114)**. It contains **no Amazon in the US** (0 of 538 offers),
  because Amazon stays out of Google Shopping there.
- DataForSEO's Amazon data costs $0.003 a search and returns about 50 listings with price, rating,
  review count and "bought in the past month". It has **no seller names** (each listing is Amazon's own)
  and **no United Kingdom location** (the list has the US, India, Germany, France and others).
- **Decision:** build on Google Shopping only. Amazon would add value only for the US, where Amazon is
  the biggest missing competitor. Treat it as an optional later add-on, not part of phases 1 to 3.

## Cost

- Google Shopping: **$0.002 a search**. One tracked product, refreshed weekly: about **$0.10 a year**.
  The weekly refresh in the plan is confirmed.
- Per market: a client selling in three countries costs three times as much per product, as planned.
- Amazon, if added later: $0.003 a search.

## What this does not prove

- Only 10 products, mostly sporting goods and everyday items. Niche or local products (handmade, regional
  brands) are untested; confidence labels have to say "Low" when a search returns few offers.
- Prices exclude shipping and tax and are a one-time snapshot. Whether weekly readings are stable is
  measured in phase 1 (two runs).
- Matching quality was judged by reading the offers for five products, not by a labelled test set.
- The English embedding model is weak for German titles. That is one more reason not to gate on it.

## Real fixtures saved for tests

Trimmed real responses (about 40 KB each) in `apps/api/tests/fixtures/competitor_pricing/`:
`google_us_cricket_bat.json`, `google_uk_badminton_racket.json`, `google_in_protein_powder.json`,
`google_de_water_bottle.json`, `amazon_in_cricket_bat.json`. They parse to the same offer counts as the
full responses (55, 45, 48, 55). The full set of 45 raw responses stays in the working folder, not in git.

## Next

Phase 1 (core, about 5 days) can start, built on the three changes above. Order: migration and shared
price cache, the statistics (percentile, band, closest matches) with tests against these fixtures, the
weekly job, the `price-position` endpoint, then the product-page card. US first; the UK, India and
Germany are switched on one at a time afterwards.
