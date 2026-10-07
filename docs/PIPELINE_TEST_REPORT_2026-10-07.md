# Production test report: the analysis that runs when a client uploads products

Date: 2026-10-06 and 2026-10-07. Written before the test clients were deleted.

## The test client

"ZZ Pipeline Test (delete me)": 15 products in 5 categories (fitness, pets, home, tech accessories, apparel), 6,287 rows of
sales over 30 weeks in three channels (Amazon, Shopify, Etsy) with a promo week, a stockout, returns, one surge, and two products
with only 6 weeks of history. Each run created a fresh client, uploaded the sales first and then the catalog through the real
endpoints on the production server, and watched the analysis start by itself.

## The four runs

| | Run 1 | Run 2 | Run 3 | Run 4 |
|---|---|---|---|---|
| Client (org id starts) | f96001a8 | 81fcff4f | d1b1fe43 | 76f4aa74 |
| Code on the server | ea30284 + guard ef4695d | + fixes da9f1f2 | + 629a276 | + 16d7d5b |
| Start (UTC, 2026-10-07) | 00:23 | 01:34 | 12:55 | 13:38 |
| Time end to end | never finished (ended by a deploy after about an hour) | 8 min 31 s | 20 min 12 s | 31 min 18 s |
| Cost recorded on the run | $0.596 | $0.582 | $0.367 | $0.355 |
| Real cost (incl. spend the run did not record) | about $1.25 | $0.58 | about $1.10 | $0.36 |
| Where the time went | analysis stuck 40+ min | all steps under 4 min | social step timed out at 15 min | analysis step 25 min |
| Result | table shown at 25 min, no trend matches, social failed | complete | complete, social data arrived late | complete |

"Real cost" adds the Apify spend the run failed to record: $0.65 in run 1 (the step crashed after paying) and $0.73 in run 3
(the step timed out while the engine kept working).

### Step times (seconds)

| Step | Run 1 | Run 2 | Run 3 | Run 4 |
|---|---|---|---|---|
| Read products | 34 | 30 | 30 | 2 |
| Google history | 210 | 70 | 80 | 42 |
| Search volume | 0 | 0 | 0 | 1 |
| Market signals | 191 | 80 | 120 | 34 |
| Social buzz | 460 (crashed) | 241 | 900 (timed out) | 275 |
| Competitor prices | 70 | 80 | 60 | 29 |
| Matching trends | never finished | 10 | 10 | 1,494 |
| Forecasts | not reached | 0 | 0 | 0 |

## What it cost in total

| | Amount |
|---|---|
| Google history, volume, market signals, prices (as recorded by the four runs) | about $1.33 |
| Social data in the four runs (Apify, as reported by the engine) | about $1.95 |
| **The four runs together** | **about $3.28** |
| My cost-measuring probes and live checks on the local stack (Apify) | about $0.84 |
| Apify month to date, on the account's own meter | $4.97 of the $19 limit ($3.01 since run 1, including the daily scheduled pulls) |

DataForSEO's own balance was not read; its figure is the cost the runs recorded.

Per upload, with caches warm, a 15-product client now costs about $0.36 to $0.60. A completely new client with unseen products
costs about $1.10 to $1.70, mostly the video samples.

## Bugs found and fixed

| # | Found in | What was wrong | Fix | Commit |
|---|---|---|---|---|
| 1 | run 1 | The social step crashed (a list of problems where text was expected) and recorded $0 for money it had spent | problems are text or lists of text; the cost is always counted | 6174c99 |
| 2 | run 1 | The "matching trends" step ran trend detection for the whole platform inline: 880+ model calls, over 40 minutes | the step runs only this client's stages; new signals become trends at the next hourly run | da9f1f2 |
| 3 | run 1 | Signal ingest asked the model about each rising search one at a time | four at a time | 6174c99 |
| 4 | run 1 | Social buzz stayed hidden until the slow ingest of everything else finished | the table reads freshly collected videos directly | 6174c99 |
| 5 | run 1 | A second upload or "Analyse again" paid Apify again for the same hashtags and videos | skips hashtags counted today and phrases sampled in the last 3 days | ef4695d |
| 6 | run 2 | AI search phrases too specific: 4 of 15 products had 0 searches a month ("braided usbc cable") | shorter phrases asked for, "usbc" and hyphens fixed, volume also looked up under broader phrases and labelled, hashtag fallback to the broadest tag | 629a276 |
| 7 | probe | Video yield: Apify was never asked for recent videos, so it paid for old ones and dropped them (2 of 15 TikTok videos under 14 days old, some 674 days) | TikTok past week, most liked; YouTube week by views: 8 of 8 recent. 32 videos for $0.13 instead of 21 for $0.55 | 629a276 |
| 8 | live check | A made-up hashtag (6 posts) counted as data, so the broader tag was never tried | a tag needs 100+ posts to count (an assumption) | 629a276 |
| 9 | run 2 | Virality showed "Building a baseline" for 14 of 15 products | videos for every phrase, counters daily and only when due (second count after 6 days instead of up to 13), the cell shows reach and the date growth first shows | 629a276 |
| 10 | run 3 | The social step timed out at 15 minutes: phrases in groups of four each waiting for their slowest TikTok run, counters before videos | a rolling pool of 10 Apify runs, counters and videos together; engine wait raised to 20 minutes. 6 phrases in 313 s | 16d7d5b |
| 11 | run 4 | Relevance scoring classified every signal of a trend for buying intent, one at a time: 340 calls, 25 minutes | at most 40 per trend per run, newest first, six at a time; answers kept | d2468a2 |

Two mistakes of my own, caught before they reached production: a patch that duplicated a function so the old logic still ran
(found by a test that expected the new budget), and a test script that could not find the app code (failed at start, nothing
created).

Every fix has a test, and breaking each one on purpose made a test fail. Final test counts: API suite all passing, ingestion
engine 101, forecasting engine 36, web 127.

## Found by the fifth run, after the later fixes

| # | What was wrong | Fix | Commit |
|---|---|---|---|
| 12 | After the release that added the daily spend guard, **no upload started an analysis**. The guard reads spend across all clients through a cross-tenant database login; the AWS compose file gave it to the API and the migration service but not to the worker that runs the import. The worker looked for a database on localhost; the error was swallowed by design so an import never fails, so nothing showed. Found because the run's output stopped after the catalog upload | the worker gets the login; a guard that cannot be read no longer stops the analysis (it logs and starts the run); the upload result tells the client when the analysis could not start; a test fails if the API, worker or migration service lacks the login in the compose file (it fails on the file as it was) | 5a1ae93 |

Lesson recorded: a failure that is hidden on purpose must still show somewhere a person looks (now the upload result), and a setting
that code reads must be checked in the file that deploys it (now a test).

## Run 5: everything deployed (2026-10-07, 17:55 UTC, client eccb324c, server 5a1ae93)

| | |
|---|---|
| Start to finish | **4 min 37 s** from the first upload (the analysis itself 4 min 7 s); it started by itself when the catalog landed |
| Recorded cost | **$0.126** ($0.09 market signals, $0.036 social); everything else was already cached |
| Steps | six of eight finished within 10 seconds of starting (cached), matching trends took 10 s, social was the slowest at 4 minutes: the run lasts as long as its slowest step, as designed |
| Social attention | all 15 products ranked among the 19 phrases we track by views a day on recent videos (from #1, "t shirt" at 72,168 a day, to #17, "wireless charging stand" at 149), each as of the day its videos were collected; momentum shows "next count 2026-10-13" for all (one count so far) |
| Search volume | all 15 products have one, none 0 |
| Matching | 9 of 15 products matched to market trends, 2 active opportunities |

This was a warm run (the same 15 phrases had been collected earlier that day, so 15 hashtags and 15 phrases' videos were reused). A client
with unseen products is the case the parallel steps are for; expect about 6 minutes (the slowest step, social, about 4 to 5 minutes, plus
history and signals running beside it).

New small finding: market signals cost $0.09 even though they added nothing (0 inserted), because the keyword-volume call is paid again
for phrases already collected that day. Cheap, but worth skipping.

## Run 6: the passing run (2026-10-07, 18:16 UTC, client 24b55104, server code unchanged since run 5)

Seven fixed checks, all passed (the same checks build the PDF `Nexsys_Pipeline_Test_Report.pdf`): the analysis started by itself, all 8
steps done, every product has a search volume, a social rank and a forecast (15 of 15), cost inside the budget, run under 10 minutes.

| | |
|---|---|
| Start to finish | **7 min 42 s** (analysis only; 8 min 14 s from the first upload) |
| Recorded cost | **$0.199** ($0.101 market signals, $0.073 social, $0.011 Google history, $0.012 volume, $0.002 prices) |
| Slowest step | social, 7 min 39 s for 4 hashtag counts and 14 videos (one phrase); the other seven steps finished within 30 s of starting |
| Social attention | 15 of 15 ranked among 20 tracked phrases; momentum "next count 2026-10-13" (one count so far) |
| Matching | 9 of 15 products matched to market trends, 2 active opportunities |

Social is the long pole: a small pull took 4 minutes in run 5 and 7.5 minutes here, so its time is the Apify actors' own start-up and
run time, not our code. The 10-minute check passed with a 2 min 18 s margin.

## Still open

- Three products still get a four-word phrase ("slow feeder dog bowl", "cat scratcher lounge", "pour over coffee dripper").
- A step that times out still records $0 even though the engine keeps spending; the 20-minute wait makes this rare.
- (Fixed 2026-10-07, built not deployed: phrases that already have their keyword-volume signal are no longer sent to DataForSEO, so a repeat run no longer pays about $0.09 for 0 new signals. The signal's id has no date, so there is one per phrase for good; the engine now asks only about new phrases.)
- Momentum is a number only; a verbal label needs 30 or more readings checked 28 days later (first second counts about 13 October).
- The admin on/off switch for the analysis is not built; the daily limits (3 runs per client, $10 a day) cap the exposure meanwhile.
- Social attention time varies from 4 to 7.5 minutes for a small pull (Apify); there is little margin under 10 minutes for a client of brand-new products.
- Sentiment of products is planned (`docs/SENTIMENT_PLAN.md`), not built.

## Test clients in production

Only the run 6 client remains (24b55104-aa76-4fd2-9640-53b805f2f8ca, named "ZZ Pipeline Test (delete me)"); the other six were deleted on
2026-10-07 and a read of the organizations table confirmed it. Keep or delete this one when it is no longer needed as a reference.
