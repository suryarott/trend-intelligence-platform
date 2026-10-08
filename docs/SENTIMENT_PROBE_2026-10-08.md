# Sentiment probe, 8 October 2026

**Question:** can we tell what buyers think of a kind of product from comments and reviews, and which of the three planned sources is worth building on (`docs/SENTIMENT_PLAN.md`)?

**What was run:** one capped Apify run per source on real items the collectors had already found, then the real Gemini labelling call (`LLMClient.label_comments`) on everything that came back.
Script: `apps/ingestion-engine/scripts/apify_probe.py` (names `tiktok_comments`, `youtube_comments`, `amazon_reviews`); the labelling run was a one-off against the dev container.
**Total Apify cost $0.175**; the account's monthly usage moved from $5.534 to $5.709, the same amount. The Gemini cost was not measured (three short labelling calls).

## Findings per source

| Source (Actor) | Items | Cost | Price per item | Time | What the labels said | Verdict |
|---|---|---|---|---|---|---|
| **TikTok comments** (`clockworks/tiktok-comments-scraper`) on the viral video of a $780 designer 3-pack T-shirt | 30 comments | $0.030 | $0.001 | 9 s | 18 negative, 6 neutral, 6 off topic | **Do not use.** The "negative" comments are jokes about that one shirt's price and design ("where are my 1500 dollars", "pile of clean laundry"), not about T-shirts as a product. |
| **YouTube comments** (`streamers/youtube-comments-scraper`) on a video the collector had sampled for "t shirt" | 30 comments | $0.045 | $0.0015 | 11 s | 30 of 30 off topic | **Do not use.** The sampled video was about British accents; its comments (one a scam link) have nothing to do with T-shirts. The labeller was right to drop all 30, but a source whose sample can be entirely off topic cannot carry a number. |
| **Amazon reviews** (`junglee/amazon-reviews-scraper`) for the best-selling dog bed (B0759JPRKY), `sort: recent` was not set, so these are "top reviews" | 20 reviews | $0.100 | $0.005 | 20 reviews within about 40 s of the start | 18 positive, 2 negative, 0 off topic; agreed with the stars on 17 of 20 | **Use.** Reviews are written by buyers about the thing bought. The 3 disagreements were all 3-star reviews with mixed wording. The reasons the model gave ("takes time to fluff", "fabric punctures easily", "great orthopedic support") match what the reviews say. |

## Two things about the Amazon Actor that shaped the build

1. **It keeps crawling after it has its reviews.** It charged for 20 results, but then crawled pages 3 to 7 and stalled on a rate-limited page 8 (HTTP 400, back-off of 60 seconds, repeated) until Apify's 10-minute limit: status TIMED-OUT, 20 items, $0.10. The collector therefore gives the run a short timeout (`amazon_reviews_timeout_seconds`, 150) and the item cap, and keeps the reviews of a run that timed out after delivering them.
2. **A run cap under $0.50 is refused** ("Maximum cost per run is less than the allowed minimum of $0.50"), as for the Clockworks Actors. It is a cap, not a charge: billing is per review.

## What was built from this

- **Amazon reviews only.** Forty recent reviews (`sort: recent`) of the best-selling listing of each client phrase, once a month per phrase: about $0.20 a phrase. `apps/ingestion-engine/app/connectors/amazon_reviews.py`, task `collect_amazon_reviews`.
- **Counted by the LLM, kept as counts.** The API worker labels each review (positive, negative, neutral or off topic), stores the counts, the average stars, how often the label matched the stars, and up to 3 praise and 3 complaint phrases per phrase in `phrase_sentiment`, and deletes the review text (`app/tasks/sentiment.py`, `app/sentiment.py`).
- **Shown on the Discover page** as "What buyers say about this kind of product" with the shares, the reasons, the listing that was read and a note that it describes the kind of product, not the client's own. Under 30 on-topic reviews it says "Not enough reviews yet" and shows no percentage.
- **Free by-product:** the review-weighted star average of the listings in the newest Amazon snapshot ("Amazon buyers rate this kind of product 4.4 of 5"), which needs no new purchase because the snapshots already hold each listing's rating and review count.
- **Off until an admin turns it on.** The Admin switch `amazon_reviews` is seeded OFF by migration 0064; while it is off the daily task returns without a reason, so the batch alerts say nothing.

## Not decided by this probe

- Whether the "Mostly positive / Mixed / Mostly negative" cut-offs (70% and 50%) are right. They are a choice; the shares are always shown beside the words. Amazon reviews skew positive (18 of 20 here), so "Mostly positive" will be common. The useful part is likely the complaints and the change between months, not the label.
- Whether sentiment should feed any score. Per `docs/SENTIMENT_PLAN.md` it does not until the outcome ledger shows it helps.
- Reading the reviews of the *client's own* product (their own listing) rather than the best seller of the phrase: that needs the client's ASIN, which we do not hold.

## End-to-end run on the built code (same day, private test database)

The real collector and the real labelling job, for one phrase ("dog bed", the same best seller B0759JPRKY), `sort: recent`, 40 reviews:

| Step | Result |
|---|---|
| Collector (`_run_amazon_reviews`) | 40 reviews queued, no failures, **$0.20** (40 x $0.005). The Apify run took **39 seconds and ended SUCCEEDED**: with the item cap set (`maxItems`) the Actor stops by itself, unlike the first probe, which sent no cap and stalled until the 10-minute limit. |
| Labelling job (`_label`) | 13 positive, 26 negative, 1 neutral, 0 off topic; average **2.55 stars**; the label matched the stars on **93%** of the reviews; the 40 review texts were deleted after counting. Praise: "soft and comfortable", "easy to clean", "dogs love it". Complaints: "foam too thin", "fails to expand", "declining quality". |
| Hand check (plan step 5) | All 40 reviews were read next to their labels. Every label is defensible. The negatives are real product complaints (foam much thinner than the buyer's earlier purchase, "not the same product as before", zippers breaking, ripped covers). The positives are 4 and 5 star reviews. The two "neutral" ones are mixed reviews. Labelling the same 40 again gave 25 negative / 13 positive / 2 neutral: the model varies by one or two reviews on borderline ones. |

**What this showed:**

- **Recent reviews and the all-time rating can disagree strongly.** This listing is rated 4.6 stars overall, and the first probe's "top reviews" were 90% positive, but its 40 most recent reviews (16 May to 2 October) average 2.55 stars and complain of declining quality. That is the signal a merchant wants, and it is why the Discover page shows the recent star average next to the reading, and the all-time listing rating on a separate line.
- **"Mostly negative" will appear for popular products** whose quality has slipped, and "Mostly positive" for most others. The cut-offs stay a choice; the shares, the recent stars and the reasons are shown with the words.
- **Cost is as listed:** $0.20 a phrase, once a month.
