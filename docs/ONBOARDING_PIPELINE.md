# The analysis that runs when a client uploads products

Built 2026-10-06. Code: `apps/api/app/pipeline.py` (steps), `app/insights.py` (what the screen shows), `app/virality.py`
(virality score), `app/engines.py` (asking the two engines), `app/routers/pipeline.py` (endpoints),
`app/tasks/onboarding.py` (Celery task). Web: `components/AnalysisPanel.tsx` on the catalog page. Table: `onboarding_runs`
(migration 0059).

## Why

Before this, a new product's data trickled in over a day: each collector came round on its own schedule, and the client saw
empty screens. Now a finished catalog upload starts one run that fetches everything for the new products and shows
progress, then a row per product.

## What happens, in order

Reading the products comes first; the other seven steps are independent and run together, so a run takes as long as its slowest
step (social, about 5 minutes) instead of the sum of all of them (about 12 to 14 for a new client). Each paid step has its share of the
budget up front (history $0.75, volume $0.10, signals $0.60, prices $0.25, social the rest up to $2.00), so running together cannot spend
more than running one after another could.

A catalog upload that lands at least one product calls `start_onboarding_run`. It records a run (one at a time per client; a
run still "running" after 2 hours is marked failed) and queues the task. "Analyse again" on the catalog page does the same
(`POST /pipeline/run`, client admin and manager only).

| Step | What | Where | Cost |
|---|---|---|---|
| Reading your products | search phrases (written by the AI at upload; the product name if missing), categories | API | free |
| Google search history | 5-year Google Trends curve per phrase, 7-day cache | forecasting engine, DataForSEO | about $0.011 a phrase, run cap $0.75 |
| Search volume | monthly searches and 3-month trend | forecasting engine, DataForSEO clickstream | cents |
| Market signals | related rising searches, keyword volumes | ingestion engine, DataForSEO | run cap $0.60 |
| Social buzz and virality | hashtag counters (Instagram, TikTok), then the last week's 8 most-liked TikTok and 8 most-viewed YouTube videos for up to 15 phrases (one per category first), a few phrases at a time | ingestion engine, Apify | counters about $0.0083 a phrase, videos about $0.065 a phrase ($0.005 a TikTok video, $0.003 a YouTube video); cap $2.00 |
| Competitor prices | follows each product's Google Shopping market | API, DataForSEO | $0.002 a new search |
| Matching trends | the trends that exist matched to the client's products, then relevance, opportunity, restock advice | API (this client's stages of the scheduled jobs) | free |
| Forecasting | each product's forecast (own sales), or an early read (3 to 11 weeks), or "waiting for sales"; saved to the ledger | API | free |

New signals do NOT become trends inside the run: ingest, detection, classification and merging are platform-wide and make a model call per signal, which held the first production run for over 40 minutes. The hourly jobs do that; new signals are trends within the hour.

Every step is isolated: one failing never stops the next. Each step records status, a plain sentence and its cost on the
run row. The whole run stops spending at `ONBOARDING_BUDGET_USD` (3.00). Apify also has its own monthly guard
(`APIFY_MONTHLY_BUDGET_USD`, 18 while the account limit is $19): the social step skips itself, saying so, once the account
has used that much.

Typical cost: 15 products is about $0.30 (Google history) + $0.02 (volume) + $0.26 (signals) + $0.13 (15 hashtag counters) +
$0.98 (videos for 15 phrases) + $0.03 (prices), so about $1.70; the first production run measured $0.60 for everything but
social, which is in line. Videos are most of it. A repeat run costs a few cents: nothing counted today or sampled in the last
3 days is paid for again.

## Fixes after the first production run (2026-10-07)

- **Search phrases too specific** ("foldable aluminum laptop stand", "braided usbc cable": 0 searches a month). The AI is now asked
  for the product type in 2 or 3 words with no material or feature words, and hyphens and "usbc" are normalised
  (`clean_search_query`). A phrase that still has no volume is also looked up under its broader phrases (leading words dropped,
  down to two: `app/phrases.py`, one copy per service), each cached under its own name, and the table shows the closest one that
  has searches and says which ("for 'laptop stand'"). The same broader phrase is a hashtag option: a long phrase is counted under
  its own tag and its broadest, and the one with more posts is kept (TikTok answers for any string, so a made-up tag has a tiny answer;
  a 100-post cutoff I first used was removed because the data has no gap to put it in: `docs/THRESHOLD_EVIDENCE.md`).
- **Video yield.** The pull never asked Apify for recent videos: it paid for old ones and dropped them (unfiltered TikTok: 2 of 15
  videos under 14 days old, ages up to 674 days). Now TikTok asks for the past week, most liked (`searchSection=/video` is required
  with the filters), YouTube for the week by views: 8 of 8 from the last week, none dropped. Live check: 32 videos for $0.13, where
  the first run got 21 for $0.55. Phrases are pulled in a rolling pool of 10
  Actor runs (the account allows 32 jobs and 64 GB; the TikTok Actor uses 4 GB a run) and the counters and the videos run at the
  same time. The third production run (2026-10-07) showed why: groups of four that each waited for their slowest TikTok run (20 s to
  3 minutes, some returning nothing), with counters first and videos after, took over 20 minutes and the step timed out at 15. Live
  timing after the change: 6 fresh phrases, counters and 88 videos, 313 seconds, $0.40.
- **Virality baseline.** Videos for every phrase (not 6) give a velocity score from day one. The hashtag counters now run daily and
  count only what is due (never counted, or counted 6 days ago), so a new product's second count, and with it growth, comes 6 days
  after its first instead of up to 13. Until then the cell shows how big the conversation is ("1.8M TikTok views · 30K Instagram
  posts") and the date growth first shows.

**Purchase-intent classification (found on the fourth production run, 2026-10-07).** Relevance scoring asked the model about each signal
of a trend, one at a time (about 4 seconds each). The hourly job had attached about 340 new signals to the client's trends, so the
"Matching trends" step took over 20 minutes instead of 10 seconds. It now classifies at most 40 unclassified signals per trend per run,
newest first, six at a time; each answer is kept on its signal, so later runs continue and the intent ratio is read over everything
classified so far (`INTENT_CLASSIFICATIONS_PER_TREND`, an [ASSUMPTION]). The scheduled relevance job gets the same speed-up.

## Social attention (the column that replaced "virality")

Two measurements and no score (`app/virality.py`, pure functions, tested). The first version scored "virality" from invented
points and labelled it "Taking off / Heating up / Steady / Quiet"; measured on production, the views a day of recent videos tracks
how big a topic is (rank correlation +0.73 with monthly searches, p=0.001) and not whether it is rising (+0.08 with Google's
4-week momentum, p=0.75), so those labels were removed (`docs/THRESHOLD_EVIDENCE.md`).

- **Reach**: the views a day of the topic's newest videos (TikTok and YouTube; the median of the five fastest from the last 14
  days), measured as of the day they were collected, so it does not fade, and its **rank among the products we track** ("4th of
  19"). A rank claims nothing beyond "more attention than those below it".
- **Momentum**: the weekly change in a hashtag's total posts between the newest count and the most recent one at least 5 days
  before it, per platform, as a number ("+3.2% posts a week (TikTok)"), taken from the platform with the biggest count (which
  resolves best). With one count it says when the second is due. No verbal label until a reading has been checked against what
  happened 28 days later: 30+ readings, a positive correlation, p below 0.05.

The tag for a phrase is the one with the most posts of its own and its broadest ("foldable aluminum laptop stand" or
#laptopstand). The numbers are as of the last collection and the table says when.

## Scraping cleanup (same day)

Admin showed collectors running for things that have nothing to do with the clients' products. Found:

- The daily Apify pull searched fixed keyword sets for 7 platforms whatever the clients sold. Now it searches only the
  clients' own phrases (`APIFY_CLIENT_KEYWORDS_ONLY=true`) and does nothing when there are none; Reddit (no client-linked
  search) is dropped.
- The web scraper pointed at two practice pages. It is off by default and no longer scheduled unless
  `SCRAPE_CONNECTOR_ENABLED=true`. (It was already skipping because Admin had it switched off; skipped runs are not recorded.)
- Weekly counters (`SOCIAL_COUNTERS_ENABLED`, off until switched on) read the clients' phrases as hashtags.

## Switched on at deploy (2026-10-06)

Done on the server (migrations 0058 and 0059 applied, API worker and both engines rebuilt). Server ingestion env now has: `SOCIAL_COUNTERS_ENABLED=true`, `APIFY_PLATFORMS=instagram,tiktok,youtube`,
`APIFY_MONTHLY_BUDGET_USD=18` (raise with the Apify limit). In Admin → Sources, switch off X, Pinterest, Threads, Reddit.
A repeat run (a second upload, "Analyse again") does not pay twice: hashtags already counted today and phrases whose videos were sampled in the last 3 days are skipped, and the step says so.

## Not built

Sentiment was built after this document (2026-10-08): buyer sentiment from Amazon reviews, off until an admin turns on the `amazon_reviews` switch (`docs/FEATURE_REGISTER.md`, "Buyer sentiment"). It is not a step of this run.
