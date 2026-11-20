# Less AI, more plain code (plan, 2026-11-19)

Every hosted model call counts against `LLM_DAILY_CALL_LIMIT` (2,000 a day per market). On 2026-11-18 the two markets made
3,992 calls (S3 archive `api/llm_*`). Three jobs made 97% of them, and the data says their answers are mostly noise:

| Call | Calls on 11-18 (both markets) | What 14 days of answers show (both markets, `raw_signals`) |
|---|---|---|
| Brand-launch check (score_opportunities, saturation penalty) | ~1,920 | 5 "yes" out of ~9,200 labelled signals: the input is almost always 0 |
| Purchase intent (relevance, phrase virality) | ~1,140 | Amazon best-seller listings: 48 of 390 "buying intent" (12%); marketplace search results 1,507 of 3,392 (44%); Google rising searches 24 of 3,689 (<1%). A product listed for sale is buying intent by definition, so the model is inconsistent here |
| Explanations (score_opportunities) | ~810 | 91 distinct trends; each rewritten every 2 hours unchanged (fixed 2026-11-19: written again only when its facts change) |
| Everything else (category, trend type, names, attributes, novelty, price band, geography, rising-query check) | ~120 | |

**Done 2026-11-20:** items 1 and 2 below (brand launch and buying intent by rules, `app/intent_rules.py`; no model call).
Done 2026-11-19: per-job shares and a client reserve, the newest-40 sample, the unchanged-trend skip, explanation reuse,
and geography set from the server's market (the taxonomy had one label, so the model could only say it or nothing).

## Replace with rules (in order of calls saved)

1. **(Done 2026-11-20) Brand launch: a word list, no model.** `launch|launches|introducing|unveil|debut|now available|new collection|pre-order|coming soon|drops`
   (and the competitor-store "New at <store>:" signals, which are launches by construction). Saves ~1,900 calls a day; the input
   moves from "always 0" to something it can actually detect. Effort: 1 hour plus a test.
2. **(Done 2026-11-20) Purchase intent: by source first, words second.** Product listings (`scrape_search`, `scrape_amazon_charts`, `scrape_generic_product`,
   Amazon/Flipkart/store feeds) are buying intent. For search phrases and posts, the standard commercial modifiers: `buy|price|cost|deal|
   discount|coupon|offer|sale|cheap|best|review|vs|under \d|near me|online|shop|order`, plus India's `price in india|kharid|sasta|wala`.
   Ask the model only for social text that matches neither list, if at all. Saves ~1,100 calls a day and makes the ratio consistent.
   Effort: half a day (lists + tests against a labelled sample of today's signals).
3. **Explanations: a template.** The evidence is already structured (stage, action, matched products, sources, sample signals). A
   sentence per field ("Rising for 3 weeks in Google searches and YouTube; matches your Trail Vest; act now while it is early") is
   factual by construction, which is what §25.4's guardrail asks of the model. Keep the model as an optional "rewrite" for the
   opportunity page. Saves the rest of the explanation calls. Effort: 1 day (copy to agree with the owner).
4. **Category of news articles and trends: the embedding classifier first.** `app/category_classifier.py` already classifies by
   embedding (local, free) and is the fallback today; make it primary and ask the model only when its top two categories are close.
   Effort: half a day.
5. **Trend type: from the source families** (search, social, marketplace, news) already counted on each trend. Effort: 1 hour.
6. **Price band of a trend: from prices we already collect** (the matched products' Google Shopping band, `merchant_search_prices`),
   instead of guessing from the trend's name. Effort: half a day.
7. **Novelty: from the phrase's five-year Google Trends series** (`keyword_market_trends`): no interest two years ago and rising now is
   new. Effort: half a day.
8. **Rising-query relevance (`app/query_relevance.py`): embedding similarity to the seed phrase** with a threshold, the model only near it.

## Keep the model for

Catalogue attributes and the search phrase (`extract_attributes`: messy seller titles, client-facing, once per product), trend names
(`canonicalize`, a few a day), review and comment sentiment (weekly, small), and listing copy (generative, on request). With 1 and 2
done the daily count drops from ~4,000 to a few hundred, so the 2,000 limit stops being a constraint.

## How to check

Before each switch, label a sample of 200 of the market's signals both ways and compare; after it, the per-job counters
(`llm_calls:<date>:<job>` in Redis) and the archive's new `job` and `market` fields show the effect per market.
