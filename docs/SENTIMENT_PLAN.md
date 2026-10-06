# Sentiment analysis of products: plan (not built)

Written 2026-10-06. Goal: for each product (or its phrase), what people say about it and whether it is positive, negative or
mixed, with the reasons ("runs small", "great grip"), shown beside virality on the catalog page.

## Where the words come from

| Source | Apify actor (to probe before building) | What it gives | Notes |
|---|---|---|---|
| TikTok comments | `clockworks/tiktok-comments-scraper` | comments on the videos we already sample for virality | cheap to extend: we already hold the video URLs |
| YouTube comments | `streamers/youtube-comments-scraper` | comments on sampled videos | same |
| Amazon reviews | `junglee/amazon-reviews-scraper` | star rating and review text for the same kind of product | strongest signal on quality; needs the product's Amazon page (we can find it from the Google Shopping match) |

Prices per result are **[ASSUMPTION]** until probed the way `docs/APIFY_PROBE_2026-10.md` probed the counters: run each actor
once on a handful of items, compare the bill with the account delta, then write the real figures here. Budget the first
probe at about $0.50 in total.

## How it would work

1. After the virality videos are sampled, take the top 3 videos per phrase by views and fetch up to 50 comments each.
2. Batch the comments (about 100 per call) to Gemini with a fixed instruction: label each comment positive, negative,
   neutral or not about the product, and list at most two reasons. One call per batch; the free tier covers a few hundred
   calls a day (`app/llm.py` already wraps Gemini).
3. Store per comment label and per phrase a summary in a new table (`product_sentiment`, one row per phrase per week:
   counts by label, top reasons, sample size, source mix). Raw comment text is kept only if the client-text storage decision
   allows it (see `docs/DATA_STORAGE_MAP.md`); the labels and counts are what the screen needs.
4. Score: share positive minus share negative, shown as a label ("Mostly positive", "Mixed", "Mostly negative") with the
   sample size beside it. Under 30 comments it says "Not enough comments yet", never a number.

## Honesty rules

- Comments on a viral video are about the video, not the product. The model labels "not about the product" and those are
  dropped before counting.
- Sentiment of a hashtag is not sentiment of the client's product. The column says "about this kind of product", not "about
  yours", unless the reviews come from that product's own page.
- No sentiment feeds the trend or opportunity score until the outcome ledger (`docs/OUTCOME_LEDGER.md`) shows it helps.

## Cost shape

For 12 products: 6 phrases x 3 videos x 50 comments = 900 comments a run, a few cents of Apify plus a handful of Gemini
calls. Amazon reviews add per-review charges: cap at 100 reviews per product. Kept inside the same run budget
(`ONBOARDING_BUDGET_USD`) and the Apify monthly guard.

## Order of work

1. Probe the three actors (about $0.50). 2. Table and Gemini labelling with a fake in tests. 3. A step in the pipeline after
"Social buzz". 4. A column on the insights table. 5. Look at 20 labelled comments by hand before trusting any number.
