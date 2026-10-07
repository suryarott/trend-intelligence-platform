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

A catalog upload that lands at least one product calls `start_onboarding_run`. It records a run (one at a time per client; a
run still "running" after 2 hours is marked failed) and queues the task. "Analyse again" on the catalog page does the same
(`POST /pipeline/run`, client admin and manager only).

| Step | What | Where | Cost |
|---|---|---|---|
| Reading your products | search phrases (written by the AI at upload; the product name if missing), categories | API | free |
| Google search history | 5-year Google Trends curve per phrase, 7-day cache | forecasting engine, DataForSEO | about $0.011 a phrase, run cap $0.75 |
| Search volume | monthly searches and 3-month trend | forecasting engine, DataForSEO clickstream | cents |
| Market signals | related rising searches, keyword volumes | ingestion engine, DataForSEO | run cap $0.60 |
| Social buzz and virality | hashtag counters (Instagram, TikTok), then a sample of 15 recent videos each for TikTok and YouTube for up to 6 phrases (one per category first) | ingestion engine, Apify | counters about $0.0083 a phrase, TikTok videos about $0.075 a phrase, YouTube about $0.045; cap $2.00 |
| Competitor prices | follows each product's Google Shopping market | API, DataForSEO | $0.002 a new search |
| Matching trends | the trends that exist matched to the client's products, then relevance, opportunity, restock advice | API (this client's stages of the scheduled jobs) | free |
| Forecasting | each product's forecast (own sales), or an early read (3 to 11 weeks), or "waiting for sales"; saved to the ledger | API | free |

New signals do NOT become trends inside the run: ingest, detection, classification and merging are platform-wide and make a model call per signal, which held the first production run for over 40 minutes. The hourly jobs do that; new signals are trends within the hour.

Every step is isolated: one failing never stops the next. Each step records status, a plain sentence and its cost on the
run row. The whole run stops spending at `ONBOARDING_BUDGET_USD` (3.00). Apify also has its own monthly guard
(`APIFY_MONTHLY_BUDGET_USD`, 18 while the account limit is $19): the social step skips itself, saying so, once the account
has used that much.

Typical cost: 12 products in 4 categories is about $0.13 (Google history, 12 phrases) + $0.02 (volume) + $0.05 (signals) +
$0.72 (videos for 6 phrases) + $0.10 (12 hashtag counters) + $0.02 (prices), so about $1.05. 15 products is about $1.10: the
video sample, which does not grow with the product count, is most of it.

## Virality (the "Social buzz" column)

A number we can repeat, from two measurements (`app/virality.py`, pure functions, tested):

- **Growth**: weekly % change of a hashtag's total posts between two snapshots at least 5 days apart (Instagram and TikTok).
  0% maps to 0, 0.5% to 25, 2% to 50, 5% to 75, 10% or more to 100. TikTok counts 0.6, Instagram 0.4.
- **Velocity**: views per day of videos posted in the last 14 days (TikTok, YouTube): the median of the best five, on a log
  scale (500 a day is about 19, 500,000 a day is 100), plus 10 if likes, comments and shares are 10% or more of views. Needs
  at least 3 videos.

The score is the average of what exists. 75+ "Taking off", 50+ "Heating up", 25+ "Steady", else "Quiet"; with no data it says
"Building a baseline" instead of 0. A flag says when social disagrees with Google's reading (not an input to the score).
**Every threshold is an [ASSUMPTION]** to tune once a few weeks of counters exist; the first upload has one snapshot, so it
rests on velocity until the second weekly snapshot.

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

Sentiment is planned, not built: `docs/SENTIMENT_PLAN.md`.
