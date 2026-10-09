# DataForSEO training data — plan

**Status (2026-10-09):** steps 2 to 5 are done for all ten categories; no model is live (the corrected growth calculation is, since 2026-10-09). Results, cost ($17.45 of the
$25 cap) and the recommendation are in `docs/SEARCH_DEMAND_MODEL_REPORT.md`; the short version is that the model works but
nearly all of it is seasonality, a two-line seasonal rule gets most of the way, and a clean forward test is set up for
December. Written 2026-09-28 after DataForSEO quoted prices for four bulk datasets. Numbers below come from DataForSEO's
pricing pages and from two live probes run the same day (total spend $0.0396). Deviations from the plan when built:
`keyword_suggestions` only (the ideas endpoint drifts off the seed), category = the seed's category, an extra audit list
chosen without looking at growth, and a corrected growth calculation (the old one had the wrong sign).

## The short answer

Don't buy the datasets. Pull only the keywords we need through the API we
already pay for. For our categories that costs about **$20 once and about
$7 a month**, against a quote of **$50,000 once plus $40,000 a month**.

The datasets are priced for companies that need the whole of Google. We
need a few tens of thousands of shopping keywords, with as much history
as possible. The API gives us that history (back to November 2018) for
about a hundredth of a cent per keyword.

## The quote next to the API

| Dataset quoted | Quote | What we actually need from it | Same thing via the API |
|---|---|---|---|
| Google Keywords, US English (1B+ keywords) | $50,000, or $40,000/update on a yearly plan | ~50,000 shopping keywords in our categories, with monthly history | ~$20 once, ~$7/month to refresh |
| Google Keywords, US Spanish (176M) | $8,800 | Nothing yet. Only if a pilot targets Spanish-speaking US shoppers | Same per-keyword price as English (~$20 for 50,000) |
| Amazon Products, US (21M rows) | $3,150 | Nothing for the first model | $0.0015 per Amazon search (10,000 searches ≈ $15), later and only if needed |
| SERP, India Hindi (11M) | $1,650 | Nothing. Search result pages aren't an input to anything we plan | — |

Break-even, to show how far away it is: the US English dataset would only
be cheaper than the API if we needed history for more than about
**365 million** keywords. The $40,000 monthly update compares with ~$7.

## Why the dataset is the wrong shape for us, not only the wrong price

1. **Most of it is noise for our use.** The live probe pulled the top
   keywords DataForSEO files under one category: the first ten were
   misspellings of "youtube" ("yout7be", "6youtube"…) and an adult site.
   A billion-keyword dump is mostly that. We'd pay $50,000 and then spend
   engineering time throwing 99.99% of it away.
2. **Training needs depth, not breadth.** A model that learns "what does a
   keyword look like three months before it takes off" needs many months
   of history per keyword. The API returns 94 months per keyword. Before
   buying anything, the rep should confirm how many months the dataset
   rows actually carry (the question is in the reply below).

## What we're training, and why it's unblocked now

There are two different models. Only the first one can start now.

**Model 1 — search-demand growth (new, starts now).** Given a keyword's
monthly searches up to month *t*, predict how much they grow over the
next three months. The answer for every past month is already in the
history itself, so this needs **no client data at all**. That matters: the
existing forecasting plan's pooled model is blocked on the BR-010 consent
decision (`FORECASTING_ENGINE_PLAN.md` §6), and this one isn't.

It replaces the weakest input in today's DemandSignal: the "last 3 months
vs everything before" growth calculation in
`apps/forecasting-engine/app/connectors/dataforseo_clickstream.py`
(`_growth_pct`), which feeds `search_volume_contribution` in
`app/jobs/demand_signal.py`. That calculation can't tell a seasonal bump
(sunscreen in May) from a real breakout; a model trained on 94 months can.

**Model 2 — client sales forecasting (existing Phase 2, still blocked).**
DataForSEO can't supply sales numbers, and no dataset can. What it can do:
when a client uploads two years of sales, we fetch search history for
their products' keywords for exactly those months, for cents, and use it
as input features. That's step 7 below; it waits on BR-010 like before.

## What the live probes showed (2026-09-28)

| Call | Cost | Finding |
|---|---|---|
| `dataforseo_labs/google/historical_search_volume/live`, 5 keywords | $0.0126 | 94 monthly values per keyword (Nov 2018 – Aug 2026). Price is $0.012 per call + $0.00012 per keyword, up to 700 keywords per call. Also returns CPC, competition, search-result features and difficulty at no extra cost. |
| `dataforseo_labs/google/keywords_for_categories/live`, 10 rows | $0.0132 | 296,420 keywords in the category; the top ones were "youtube" typos and adult terms. **Not usable without seeds and filters.** |
| `dataforseo_labs/google/keyword_ideas/live`, 3 fitness seeds, 15 rows | $0.0138 | 11,661 ideas above 500 searches/month. On topic, but mixed with services ("yoga near me", "low-cost gym franchise"). Needs a product-intent filter. |

Two data quirks to design around:
- Google's volumes come in buckets (823,000, 368,000, 90,500…), not exact
  counts. Model on log scale and ignore keywords under a volume floor.
- Some keywords start later ("stanley cup" from March 2019). Missing
  months mean "below Google's reporting threshold", not "no data".

## Gap in today's code

`app/keyword_cache.py` stores only the latest volume and one growth
percentage per keyword. The weekly Clickstream call already returns 12
months of history per keyword, and we threw it away every week.
**Fixed 2026-09-28:** every DataForSEO response is now saved whole to S3
(`apps/*/app/raw_archive.py`, bucket from `infra/terraform/s3.tf`), so
from the first AWS run onward nothing we pay for is lost.

**Where training data lives (decided 2026-09-28):** S3, not RDS. RDS holds
client data and derived results only. Search history is fetched data, so
it stays as files in the raw bucket and the training step reads them from
there. No new RDS tables for this plan.

## Steps

Each step lists what gets built, what it costs, and how we know it worked.

### 0. Decisions and the reply (you, ~1 day)
- Send the reply below (decline for now, two questions).
- Pick scope: the two pilot categories first (~$4), or all nine (~$20).
- Approve a hard spend cap for steps 2–3. Suggested: $25. Current DataForSEO
  balance: $50.38.

### 1. Keep what we pay for (done 2026-09-28, goes live with the AWS redeploy)
- Every DataForSEO response is saved untouched to S3 under
  `api/<source>/dt=<date>/`. The weekly Clickstream refresh lands there as
  `api/dataforseo_clickstream_bulk/…`.
- Series from different sources are never mixed in one training row: the
  source is in the path.
- **Done when:** the first Monday run after the redeploy leaves objects
  under that path.

### 2. Build the keyword list (~$3 for pilot categories, ~$13 for all nine)
- One script, `apps/forecasting-engine/scripts/build_keyword_universe.py`.
  Seeds: `app/category_keywords.py`, client product names, and names of
  detected trends.
- Calls `keyword_suggestions` (keywords containing the seed) and
  `keyword_ideas` (related keywords), 1,000 rows per call at $0.132 per call.
  Not `keywords_for_categories` — the probe showed it's mostly junk.
- Filters: at least 100 searches/month (low on purpose, see "hindsight
  bias" below), commercial or transactional intent, drop "near me" and
  service terms, drop navigational queries for non-retail sites.
- Category assignment and off-topic removal reuse the embedding classifier
  that already exists (`apps/api/app/category_classifier.py`'s approach);
  anything below a similarity threshold is dropped.
- Target ~5,000 keywords per category. The raw responses go to S3 through
  the same `archive()` helper, and the final list is saved there as one
  file (`keyword-universe/<date>.json.gz`).
- **Hard dollar cap:** every response carries its real `cost`; the script
  stops when the running total reaches the cap, and checks the account
  balance (`appendix/user_data`, free) before and after. Off unless
  `DATAFORSEO_CONNECTOR_ENABLED` is on, like every other DataForSEO call.
- **Done when:** an analyst reads 50 random keywords per category and
  finds at least 45 are things a shop in that category could sell.

### 3. Backfill history (~$1.40 per 10,000 keywords; ~$7 for 50,000)
- `historical_search_volume`, 700 keywords per call ($0.096 per call).
- Responses go to S3 under `api/dataforseo_historical_search_volume/…`.
- Resumable: skips keywords already in this month's objects, so a crash
  halfway doesn't pay twice. Same dollar cap as step 2.
- **Done when:** S3 holds ~90 months for most keywords, and the run's
  reported cost matches the balance change.

### 4. Training set and baselines (code, no spend)
- Reads the history files from S3 (the app server's role can't read the
  bucket; run this with an admin user, e.g. `terraform-cli`). If reading
  thousands of small JSON files gets slow, convert them once to a single
  Parquet file; not before.
- One row per keyword per month. Inputs: the last 12 months (log scale),
  3/6/12-month growth, same month last year (seasonality), how volatile the
  keyword is, how new it is, category, CPC, competition, intent, and the
  category's own growth. Answer to learn: growth over the next 3 months.
- Split by time, never randomly: train on months up to mid-2024, tune on
  mid-2024 to mid-2025, final test on mid-2025 to mid-2026. 50,000 keywords ×
  ~80 usable months ≈ 4 million rows, fine on a laptop CPU.
- Two baselines the model has to beat: today's `_growth_pct`, and "same
  as this month last year".
- **Done when:** a short report shows, for the test period, how often each
  baseline's top-50 growth picks each month really grew (Precision@50), plus
  the error on growth itself.

### 5. Train and gate the model (code, no spend)
- LightGBM (already the plan's choice for Phase 2; added to
  `requirements.txt` in this step, not before).
- Publish only if it beats both baselines on the test period by a margin
  agreed in advance (suggested: +10 points Precision@50). Otherwise stop
  and write down why — a formula we understand beats a model that
  doesn't earn its place.
- Goes live as a new `forecast_rules` version through the existing Admin
  simulate → publish → rollback flow, so nothing changes silently and old
  scores keep their version.
- **Done when:** Admin simulate shows old vs new DemandSignal side by side
  on real products, and the publish record carries the test numbers.

### 6. Monthly refresh (~$7/month for 50,000 keywords)
- A beat job mid-month (Google's previous month has landed by then)
  re-pulls history for the keyword list and adds keywords from newly
  detected trends.
- Retrain quarterly; each retrain goes through the same publish gate.
  Never automatic.

### 7. Later: features for client sales forecasting (cents per client)
- When a client's sales history qualifies (8+ weeks, existing
  `forecast_outcomes` job), backfill search history for their product
  keywords for the same months. Waits on BR-010 like the rest of Phase 2.

## Cost summary

| | Pilot (2 categories, ~10k keywords) | All categories (~50k) | Stretch (~250k) |
|---|---|---|---|
| Keyword list (step 2) | ~$2.60 | ~$13 | ~$66 |
| History backfill (step 3) | ~$1.40 | ~$7 | ~$34 |
| **One-off total** | **~$4** | **~$20** | **~$100** |
| Monthly refresh (step 6) | ~$1.40 | ~$7 | ~$34 |

Discovery assumes we pull about twice as many rows as we keep, because of
overlap between seeds and filtering.

## Guardrails

- Hard dollar cap per script run from the real `cost` field, plus the
  existing `dataforseo_connector_enabled` switch.
- Raw search series stay internal. Clients see derived signals (scores,
  growth labels), never a resold copy of DataForSEO's data. That keeps us
  clear of the ToS §7.1 clause about not competing with the search engines,
  and of reselling.
- Only the Google Ads-sourced Labs endpoints in steps 1–6. Google Trends
  resale and Amazon/Google Shopping search pages are Tier 2 per
  `DATA_ACQUISITION_TIERS.md`, and stay out unless decided separately.

## Risks worth knowing about

- **Hindsight bias.** Discovery returns keywords that are popular *today*,
  so the list over-represents keywords that did take off. A model trained
  only on winners learns "everything grows". Mitigation: the low volume
  floor keeps declining and flat keywords in, and the test report shows
  results separately for keywords that were small at the start of the test
  period.
- **Search growth isn't sales growth.** Model 1 predicts search demand. It
  enters DemandSignal as one weighted input next to opportunity, category
  and lifecycle, not as a unit forecast.
- **Revised history.** History pulled today may differ slightly from what
  was visible at the time. Small leak into the backtest; accepted and noted
  in the report.
- **Bucketed volumes.** Covered by the log scale and the volume floor.

## Suggested reply to DataForSEO

> Thanks for the quote. We're not ready for a dataset purchase at these
> prices and will use the API for now. Two questions for later: (1) How
> many months of search-volume history does each row in the US English
> Google Keywords database carry? (2) Is storing API results long-term and
> using them to train internal models, with only derived scores shown to
> our clients, within your terms?
