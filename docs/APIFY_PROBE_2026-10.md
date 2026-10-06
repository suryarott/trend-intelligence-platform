# Apify probe, 4 October 2026

**Question:** which Apify Actors give us numbers we can measure again and again, so social data can (1) cross-check a client's catalogue and adjust inventory suggestions, and (2) feed a model of which trends will take off?

**Why now:** the roughly 50 small test runs so far (26 September to 4 October) returned posts, not measurements. A pull is a sample of top posts once a day; its size is our own cap. See the 2026-10-04 audit in `docs/FEATURE_REGISTER.md` (Apify row).

**What was run:** 12 capped runs on three catalogue keywords (bluetooth speaker, dog bed, cricket bat). **Total cost $1.09**; account usage this month $1.34. Reusable script: `apps/ingestion-engine/scripts/apify_probe.py` (raw output goes to the temp folder, not the repo). The account is on the **Starter plan ($19, $19 usage limit)**, so a $49 monthly budget needs the usage limit raised in the Apify console. Our price tier (BRONZE) matched the measured costs below.

## Findings per source

| Source (Actor) | What came back | Repeatable? | Cost | Verdict |
|---|---|---|---|---|
| **Instagram hashtag counters** (`apify/instagram-hashtag-analytics-scraper`) | Total posts per hashtag (#dogbed 887K, #bluetoothspeaker 960K, #cricketbat 587K) plus related hashtags with their own counts | **Identical on a repeat run.** Weekly growth still to confirm with a second snapshot (counts are rounded to 10 posts) | $0.002 per hashtag | **Use.** Weekly counter and a free list of related, similar-sounding tags |
| **TikTok hashtag counters** (`parseforge/tiktok-hashtag-analytics-scraper`) | Total posts and total views per hashtag (#dogbed 173K posts, 1.76B views; #cricketbat 65K, 670M); top videos and creators when it has them | Not yet repeated | $0.0063 per hashtag, about 30 s each | **Use** with the Instagram counters |
| **TikTok videos, past week** (`clockworks/tiktok-scraper` with `videoSearchDateFilter=PAST_WEEK`, `videoSearchSorting=LATEST`) | Plays, likes, comments, shares, saves, author followers, language, country, hashtags. All videos 1 to 6 days old; 86% English; US, Pakistan, Australia and UK lead | **Noisy.** A repeat for "cricket bat" shared only 11 of the earlier 19 videos; median plays swung 10,372 to 2,465. The count asked for is not a count of the week's videos (19 in a 3-keyword run, 55 in a single-keyword run) | $0.005 per video (result + date filter + sort), about 5 s per video | **Evidence only** (links, viral outliers such as 4.1M plays from 393K followers). Not an input to inventory maths |
| **YouTube, past week by views** (`streamers/youtube-scraper`, `dateFilter=week`, `sortingOrder=views`) | Views, likes, comments, channel subscribers, date; all 2 to 7 days old | Not yet repeated | $0.003 per video, about 2 min for 45 | **Evidence only.** One in three results was off-topic ("dog bed" returned a video about dog mess under a bed) |
| **TikTok trending hashtags** (`webdata_labs/tiktok-hashtag-trends-scraper`) | Rank, 7-day posts and views, `momentum`, `trendStage` (rising / breakout / fading), daily curve, top creators, per industry | Not yet repeated | $0.002 per row | **Category mood only.** Only the top 3 per industry come back and they are seasonal or event tags (#october1st, #thisishalloween, #fortnitemares, #vmas2026); a few product-like (#toiletcleaning, #bedroomrefresh, #teethcare). `momentum` saturates at 100 |
| Instagram posts (`apify/instagram-hashtag-scraper`) | The 15 newest posts per hashtag, all posted that day: half have 0 likes, the rest 1 to 79 | Spacing of the 15 newest posts was about 5 to 6 hours for all three tags, so it is not a velocity measure | $0.0023 per post | **Drop** for strength. Good only for captions and hashtags |
| TikTok Creative Center (`clockworks/tiktok-trends-scraper`) | Nothing: the request to ads.tiktok.com failed ("No data received") | n/a | $0.001 | **Does not work now** |
| TikTok Creative Center (`doliz/tiktok-creative-center-scraper`) | Asked for a TikTok login cookie | n/a | $0.002 | **Rejected**: it breaks our no-login rule |

## What this means for the two goals

1. **Cross-check the catalogue and adjust inventory suggestions.** Only repeatable, deterministic numbers should move stock suggestions: the Google Trends curve (built) and the weekly growth of the hashtag counters (Instagram and TikTok). Video samples are too noisy to be inputs; show them as evidence next to the numbers, with an "agree / disagree" flag against the Google Trends direction. A multiplier on restock sizes should wait until it can be checked against sales outcomes.
2. **Forecast which trends will take off.** This needs history, and history only exists once the cheap weekly counters have been running for a few months. Starting them is the most valuable thing to do now. The trending-hashtag feed adds category mood; product-level take-off signals come from counter acceleration confirmed by Google Trends.

## Problems found in today's connector (`apify_social.py`)

- It never sets the date filter or sort, so it pays for old posts: ages from 1 to 716 days, median 46. It then drops posts over 30 days old after paying for them.
- Several keywords in one TikTok run under-deliver (a run reported "Scraped 1/3 search queries"). Use one run per keyword.
- Clockworks Actors reject a run cap under $0.50. The default `apify_max_charge_usd_per_run` of 0.50 is exactly at the limit; do not lower it.
- Reddit searches fixed subreddits, not the clients' products.

## Proposed weekly collector (45 distinct keywords, Bronze prices)

| Step | Per week | Per month |
|---|---|---|
| Instagram counters + related tags | $0.09 | $0.4 |
| TikTok counters | $0.28 | $1.2 |
| Trending-hashtag feed (one run) | $0.09 | $0.4 |
| **Cheap tier (the data that forecasting needs)** | **$0.46** | **$2** |
| TikTok videos, 15 per keyword | $3.38 | $14.6 |
| YouTube videos, 15 per keyword | $2.03 | $8.8 |
| **Everything** | **$5.87** | **$25** |

Cost scales with distinct keywords, about $0.55 per keyword per month for everything. At about 90 keywords the full set reaches the $49 budget, so the video samples should be limited to products a client has opened or whose counters are moving. Store the raw output in S3 and one compact weekly row per keyword and platform in the database.

## Still to do

1. A second snapshot of the counters two days after the first, to confirm that growth is measurable above the rounding. **The cheap-tier weekly collector is built** (branch `feature/apify-weekly-counters`, `app/connectors/apify_counters.py`); snapshot 1 ran on 2026-10-04 and snapshot 2 is a scheduled task for 2026-10-06 19:30 local. After snapshot 1: TikTok totals had already moved since the probe a few hours earlier (#bluetoothspeaker +29 posts, +126,507 views; #dogbed +6 posts, +39,359 views); Instagram totals were identical to the probe, which snapshot 2 will clarify.
2. Raise the Apify usage limit to match the budget (a setting in the Apify console, not changed here).
3. Merge and deploy the collector, switch it on in the server's `.env` (`SOCIAL_COUNTERS_ENABLED=true`), then build the video evidence samples (TikTok and YouTube, 15 per keyword) on top of it.
4. Legal tier is unchanged: all of this is vendor-mediated scraping of public pages (Tier 2). The Creative Center feed reads TikTok's public business pages, and no source in the recommended set needs a login.
