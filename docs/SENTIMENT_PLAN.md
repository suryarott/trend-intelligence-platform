# Sentiment analysis of products: plan and status

Written 2026-10-06, revised 2026-10-08 after the probe (`docs/SENTIMENT_PROBE_2026-10-08.md`).
Goal: for each phrase the client sells, what buyers say about this kind of product and whether it is positive, negative or mixed,
with the reasons ("runs small", "great grip"), shown on the Discover page.

**Status:** Amazon reviews are built (off until an admin switches `amazon_reviews` on). TikTok and YouTube comments were probed and dropped.

## Where the words come from

| Source | Actor | Probe result | Decision |
|---|---|---|---|
| Amazon reviews | `axesso_data/amazon-reviews-scraper` (since 2026-10-30; was `junglee/amazon-reviews-scraper`, $0.005 a review, 17 of 20 agreed) | $0.0009 a review; 40 amazon.in reviews agreed with the stars 32 times; reasons matched the text | **Built.** 40 recent reviews of the phrase's best-selling listing, every 60 days per phrase (about $0.036) |
| TikTok comments | `clockworks/tiktok-comments-scraper` | $0.001 a comment; 18 of 30 labelled "negative" for "t shirt" were jokes about one $780 designer shirt | **Dropped.** Comments on a viral video are about the video |
| YouTube comments | `streamers/youtube-comments-scraper` | $0.0015 a comment; the sampled video was about British accents: 30 of 30 comments off topic | **Dropped.** The video sample can be entirely off topic |

## How it works

1. The ingestion engine's daily task `collect_amazon_reviews` (05:30 UTC) takes the client phrases whose newest Amazon snapshot is under 8 days old, picks the
   listing that sells most (Amazon's own rounded sales, then review count) among those with at least 100 reviews, skips phrases read in the last 30 days or still
   waiting, and fetches 40 recent reviews for at most 5 phrases a run. Stops: the env flag, the Admin switch (seeded OFF), a daily Redis budget of 200 reviews,
   the Apify monthly budget, a $0.50 cap per run and a 150-second run timeout (the Actor keeps crawling after it has its reviews).
2. The reviews are queued in `amazon_review_samples`. The API worker's hourly `label_review_sentiment` sends each phrase's reviews to the LLM in one call
   (`LLMClient.label_comments`): positive, negative, neutral or off topic for each review, plus up to 3 praise and 3 complaint phrases.
3. It stores the counts, the average stars, how often the label matched the stars (a quality check) and the reasons in `phrase_sentiment`, one row per phrase per day,
   and **deletes the review text**. Reviews older than 3 days still in the queue (labelling kept failing) are dropped unread.
4. `GET /discovery` returns, for the client's own phrases only, `buyers` (the newest reading of the last 90 days) and `amazon_rating` (the review-weighted star
   average of the newest snapshot's listings, which needs no purchase). The Discover page shows them.
5. Reading: share positive and share negative among the on-topic reviews. At least 70% positive is "Mostly positive", at least 50% negative is "Mostly negative",
   otherwise "Mixed". Under 30 on-topic reviews it says "Not enough reviews yet" and shows no percentage. The cut-offs are a choice, not a measurement.

## Honesty rules

- The reading is about "this kind of product" (the best seller of the client's search phrase), never about the client's own product. The page says so.
- A review that is not about the product (a courier complaint, another item) is labelled off topic and not counted.
- No sentiment feeds the trend or opportunity score until the outcome ledger (`docs/OUTCOME_LEDGER.md`) shows it helps.
- Review text is third-party text. It is held in the queue table only until it is counted (at most 3 days) and is **not** archived to S3 with the other raw API
  calls: the project's rules 2 and 5 (`docs/DATA_ACQUISITION_TIERS.md`) allow a short snippet, not the full text. Only the counts and the reasons are kept.

## Cost shape

At $0.0009 a review, 40 reviews are $0.036 a phrase, read every 60 days: a client with 12 phrases costs about $0.22 a month, and the engine reads at most 5 phrases
(about $0.18) a run. (With junglee, until 2026-10-30: $0.20 a phrase a month.) Two other costs: one LLM call per phrase, and nothing for the star average.

## Not built

- A sentiment column per product on the insights table (the reading is per phrase, not per product).
- A pipeline step that reads reviews when a client uploads products. The daily task catches a new phrase within a day or two, once its Amazon snapshot exists.
- The reviews of the client's own listing (needs their ASIN).
- A look at 20 labelled reviews by hand for each new category before trusting a number. The probe did this once for dog beds; do it when the switch is first turned on.
