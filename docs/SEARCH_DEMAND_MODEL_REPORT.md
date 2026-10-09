# Search-demand growth model: what was built, what it showed, what to do

Written 2026-10-09. Plan: `docs/DATAFORSEO_TRAINING_DATA_PLAN.md` (steps 2 to 5 done; nothing is live). All numbers come from real DataForSEO data pulled 2026-10-08/09.

## The short answer

1. **A model can predict next quarter's search growth, and almost all of what it predicts is seasonality.** On months it never saw (July 2025 to May 2026), on a keyword list chosen without looking at growth, 94% of the model's 50 best picks each month really grew by 20% or more. Picking at random gives 21%.
2. **Today's calculation is worse than useless, because it had the wrong sign.** DataForSEO lists months newest first; our code read them as oldest first, so a falling keyword showed as rising. Production stored "camping gear" at **+84%** in October; the correct figure is **-80%**. Fixed, tested and **deployed 2026-10-09** (commit `b87a90e`). It fed the demand signal, the category rollup and the product insights panel.
3. **A two-line seasonal rule gets most of the way there.** "Take the smaller of the last two years' rise in this same window" picks 89% right. The model adds 4 points on that measure (wins only 6 of 11 months), which is short of the plan's +10 bar *against this rule*. Across all keywords, not just the top 50, the model is clearly more accurate: error 13% lower than the rule, correlation 0.75 against 0.57.
4. **Not shown: telling a real breakout from a seasonal ramp.** The plan hoped a model could. The test for it (growth beyond the seasonal expectation) looked like 84% precision, but the picks turned out to be keywords the seasonal rule expected to crash that crashed less. It is not breakout detection.
5. **The model is not live; the sign fix is.** Whether to wire the model in is your call (section 7).

## 1. What was built and what it cost

| Step | Result | Cost |
|---|---|---|
| Keyword list (`scripts/build_keyword_universe.py`) | **45,299 keywords in all ten categories** (not "nine": the taxonomy has ten besides "other"). 71 seeds, three volume bands each, shopping intent only, filtered on DataForSEO's side so unwanted rows were never paid for | $8.35 |
| History (`scripts/backfill_search_history.py`) | 104 months (Jan 2018 to Aug 2026) for all 45,299; most start Nov 2018. Every keyword came back with history | $6.22 |
| Audit list (`scripts/build_audit_pool.py`) | 3,386 keywords at random alphabetical windows, chosen without looking at volume or growth; plus their history | $2.82 |
| Probes | endpoint shapes, filters, ordering | $0.06 |
| **Total by the responses** | | **$17.45** |

The account balance fell $17.71 (44.65 to 26.94). The extra $0.26 is the platform's own scheduled DataForSEO jobs running on the same account. Raw responses are in S3 under `api/dataforseo_keyword_suggestions/`, `api/dataforseo_historical_search_volume/` and `keyword-universe/`; the frozen model, reports and logs are under `models/search-growth/2026-10-09/`.

Deviations from the plan: `keyword_suggestions` only (`keyword_ideas` returned "dog" first for the seed "dog bed"); category = the seed's category, no embedding classifier; client product and trend names were not used as seeds (tenant data); the intent filter runs on the server. My read of 50 random pet-supply keywords found 44 sellable (88%, the plan asked for 90%); the misses are local grooming-salon names, which are harmless to a growth model.

## 2. How it was tested

- **Rows** are (keyword, month). **Answer:** how much the next three months average above the last three, on a log scale. **"Grew":** at least +20%.
- **Time split, never random, with a three-month gap:** train on origins up to March 2024, tune April 2024 to March 2025 (used to choose between models, never to look at results), test July 2025 onward (11 months).
- **Baselines:** today's calculation (corrected, and as it ran), the same window last year, momentum, and two simple seasonal rules (the average of the last two years' rise in this window; the smaller of the two).
- **Duplicate removal:** keywords whose last 36 months are identical are variants Google reports as one series ("high end makeup" and "high-end makeup"); only the first is kept. This cut the main list from 45,299 to 25,228 distinct series.
- Features use only data up to the origin month; a test changes the future and checks nothing at the origin moves. 37 new tests, mutation-tested (every plausible off-by-one, leak and sign slip is caught).

### Why there are two keyword lists

The first test scored 98%, which is not believable. I suspected my own list: it takes each seed's biggest keywords by *current* volume, so anything that exploded recently is always in it (for example "charger for smart phone", 140 a month for a year, then 6,600, 22,200, 33,100). I bought the audit list to find out. The score did not collapse (97.8% for the same model, 93.5% for a model trained on the audit list alone), so selection bias was not the main explanation. The picks were: "christmas handbags", "ski clothing" and "advent candle wreath" in July; "sandals" in March; graduation dresses in November. **Every one of the 50 picks each month had risen 20% or more in the same window in both of the last two years.** It is real, repeatable seasonality.

## 3. Results

**Audit list, test months, 26,054 rows. Share of each month's top 50 that really grew (random pick: 0.21):**

| Pick method | Top-50 precision | Typical next-quarter change of the picks |
|---|---|---|
| Today's calculation, corrected | 0.22 | -58% |
| Today's calculation, as it ran until 2026-10-08 (wrong sign) | 0.57 | +52% |
| Same window last year | 0.40 | +9% |
| Momentum | 0.28 | -49% |
| Average of the last two years' window | 0.56 | +63% |
| **Smaller of the last two years' window** (the simple rule) | **0.89** | +172% |
| **LightGBM model** | **0.94** | +180% |

("Typical change" is the geometric average over the picks: +180% means the next three months averaged 2.8 times the last three.) The wrong-sign calculation scoring 0.57 is not a point in its favour: search volumes bounce back after a dip, so picking recent decliners works by accident for three months.

**Across all keywords, not only the top 50 (audit list):**

| Guess of next quarter's change | Average miss (log) | Better than "no change" | Correlation with what happened |
|---|---|---|---|
| No change | 0.351 | - | - |
| Same window last year | 0.374 | -7% | 0.43 |
| Smaller of two years, scaled on the tune months | 0.279 | +21% | 0.57 |
| **LightGBM model** | **0.242** | **+31%** | **0.75** |

The model's ten deciles are in order: the 10% it ranked lowest grew 3% of the time, the 10% it ranked highest grew 79% of the time. It runs optimistic: at most levels it predicts about 0.1 more growth than happened, which is expected because both lists contain only keywords that still have 100+ searches today (dead keywords are missing).

**Main list (the model's own training list, test months):** model 0.984, simple rule 0.865, random 0.26. Higher than on the audit list, probably because the main list over-represents keywords that grew (section 2).

**The plan's gate** (the model beats today's calculation and last year's by 10 points of top-50 precision on unseen months): **passed** on the audit list, 0.94 against 0.22 and 0.40, in all 11 months. **Against the strongest simple rule:** +4 points, 6 of 11 months, **not** the +10 the plan asks. I added that benchmark after seeing the first results, and I say so: the plan's own rule is "a formula we understand beats a model that doesn't earn its place".

## 4. What this does not show

- **No breakout detection.** A second model trained to predict growth *beyond* the seasonal expectation scored 84% on the audit list, but 64% of its picks were keywords whose seasonal expectation was a hard fall (8% of all keywords are), and only 22% of its picks actually grew. It catches the rule being too pessimistic. Treat "real trend versus seasonal bump" as unproven.
- **The test is a backtest on a list chosen today.** Both lists contain only keywords that still have 100+ searches in August 2026. The picks are driven by seasonality, which survives that filter, but absolute growth levels are flattered. A clean test needs months that had not happened when the model was trained: section 6.
- **I changed the evaluation after seeing the first run** (stricter duplicate removal, two more baselines, the beyond-seasonal model). The model's settings did not change, but this is not a one-shot test.
- **US English Google searches only, and search is not sales.** A seasonal ramp in searches says "interest rises"; it is one input beside opportunity, category and lifecycle, not a unit forecast.

## 5. The wrong-sign bug (found on the way)

Both DataForSEO connectors compared "the last three list entries" with "the rest", assuming oldest-first. The real responses are newest-first (checked against stored S3 objects: first entry 2026-09 or 2026-08, last 2025-09 or 2025-10). The ingestion engine's code comment even said the opposite. Evidence from production: stored `search_volume_growth_pct` for camping gear +84.36 (correct: -79.5), snack box +49.59 (-33.5), outdoor jacket -31.54 (+46.7), cat toys -24.83 (+19.7). The wording of keyword signals ("up 20% vs. the prior period") was inverted too.

Fixed by sorting months before comparing, in both connectors, with 7 tests that fail if the bug returns. **Deployed 2026-10-09** (server `00d691d`, only the two engines were recreated). The cache keeps a value for 7 days and Monday's refresh sits right on the edge of that window, so I refreshed all 67 cached keywords by hand the same day (about $0.02): 56 changed sign (camping gear +84.4 to -79.5, snack box +49.6 to -33.5, outdoor jacket -31.5 to +46.7, cat toys -24.8 to +19.7). The product insights panel shows the corrected numbers now; DemandSignal and the category rollup pick them up at the Monday 2026-10-12 run. Corrected growth describes the past correctly; it is a poor predictor of the next quarter (0.22 above), which is a reason not to lean on it.

## 6. A clean test, already set up

The model is frozen (`models/search-growth/2026-10-09/model_A_full.txt`) and its scores for the latest month, August 2026, for all 26,416 ranked keywords are stored beside it (`forward-predictions.csv.gz`, one score per method). September to November 2026 had not happened when this was made. **From about 10 December**, pull fresh history for just the top picks of each method plus a random 700 (about 1,300 keywords, two calls, about $0.20), and compute the same top-50 precision. That settles section 4's second point, and whether the model really beats the rule.

## 7. Options and what I would do

| Option | What it gives | Cost and risk |
|---|---|---|
| **A. Deploy the sign fix only** | Stops showing falling keywords as rising. Changes demand signal numbers once | **Done 2026-10-09** |
| **B. A + show the seasonal rule** as "seasonal ramp ahead" (smaller of two years) | A plain, explainable flag with 89% top-50 precision | **Built and deployed 2026-10-09 (section 9).** A monthly history pull for each tracked keyword (about 3 cents for 100), a small table and job |
| **C. B + the LightGBM model** as the score | 13% lower error across all keywords, 0.75 vs 0.57 correlation | Adds lightgbm and scikit-learn to the service, a model file, a forecast_rules version through Admin simulate, publish and rollback; waits on the December test ideally |

**My recommendation: A (done); wait for the December test, then B or C.** The model is better overall but its edge on the rule is small where it matters (the flagged keywords), and the only evidence is a backtest. Neither B nor C should go in before the pilot's first scored forecasts, so the numbers clients see do not change under them.

## 8. Reproduce

Needs `lightgbm` and `scikit-learn` (research only, not in `requirements.txt`). Data lives in `~/trend-intel-data/` (`keyword-universe/` and `audit-pool/` with `universe.json` and `history.jsonl`) and in S3.

```
python scripts/build_keyword_universe.py --cap 12        # paid, resumable
python scripts/backfill_search_history.py --cap 8        # paid, resumable
python scripts/build_audit_pool.py --cap 3               # paid
python scripts/backfill_search_history.py --cap 1 --data-dir ~/trend-intel-data/audit-pool
python scripts/train_search_growth.py                    # free, about 15 minutes
python scripts/freeze_forward_test.py                    # free
```

The definitions (features, the answer, the baselines, the precision measure) are in `app/search_growth.py`; the keyword filters and the spend cap in `app/keyword_universe.py`; the history parser in `app/search_history.py`.

## 9. The seasonal flag (option B), built 2026-10-09

**What a client sees.** In the product table (Catalog, under "Searches / month"), one of:

- **Seasonal ramp ahead**: "Sep–Nov vs Jun–Aug: up 54%+ in each of the last two years" (green);
- **Seasonal dip ahead**: "Sep–Nov vs Jun–Aug: down 40%+ in each of the last two years" (amber);
- "No strong seasonal pattern" (grey), or nothing when there is nothing to read (under 100 searches a month, under 27 months of history, not looked up yet).

The number is the *weaker* of the two years for a ramp and the *smaller fall* for a dip, so it is the figure that held in both years. The tooltip carries the measured hit rate and "a pattern in searches through Aug 2026, not a forecast of your sales". When a long phrase has no searches, the read of its closest broader phrase is shown and says which ("for “laptop stand”"), exactly like the search volume beside it.

**Thresholds, from the unseen months** (July 2025 to May 2026, phrases with at least 27 full months of figures; both keyword lists agree):

| Flag | Rule | Flagged | Really did it next quarter (20%+ the same way) | Median actual change | Worst single month |
|---|---|---|---|---|---|
| Ramp | both years rose by at least 50% | about 7% of keywords | **82% (main list), 84% (audit list)** | +83% / +81% | 60% / 63% |
| Ramp | both years rose by at least 100% | about 3% | 89% / 92% | +149% | 66% / 67% |
| Dip | both years fell by a third or more (the mirror of +50%) | about 7% | **93% / 95%** | -54% / -55% | 80% / 86% |

(For comparison, 23 to 26% of all keywords grow 20%+ in a quarter, and 33 to 35% fall 20%+.) Dips are more reliable than ramps; both flags are right far more often than not, and neither is right every time. The number shown runs a little high for ramps (a shown +54% was a median +43% afterwards); the tooltip words claim only what the table above measured.

**How it works.** `app/search_growth.py::seasonal_outlook` applies the same definitions as the backtest to one keyword's monthly history. `app/connectors/dataforseo_history.py` fetches 94 months for up to 700 keywords a call ($0.012 + $0.00012 a keyword, a daily Redis budget, each raw response archived to S3). `app/seasonal_outlook.py` keeps only derived numbers in the global table `keyword_seasonal_outlook` (migration 0066: engine writes, API reads, no client data, no monthly series). Two triggers: the monthly job `seasonal_outlook_refresh` (16th, 03:30 UTC, every keyword the platform tracks, about 3 cents per 100) and the volume step of a client's upload (`refresh_search_volume_for`), so a new brand sees it in the same analysis run; a read from the last 25 days is not paid for again. The API adds a `seasonal` field to `/pipeline/insights`.

**What it does not do.** It does not feed the demand signal, the opportunity score or the buy list (that is option C). It is not a forecast of a client's sales and says so. It does not detect breakouts. A keyword's read is as of the newest month Google reports (Aug 2026 today), so mid-October it describes the stretch that has just started.

**Deployed 2026-10-09** (server `b018c44`, migration 0066 applied, web live on Vercel). The first production run, done by hand so the existing products did not wait for the 16th: 61 of the 67 tracked keywords read for $0.019, giving 5 ramps (boots +153% and +61% in the last two years, candles, outdoor jacket and two others), 1 dip, 51 with no strong pattern and 4 with too little history. Camping gear, which fell 29% and 42% in the last two years, is correctly "no strong pattern": neither fall reached a third in both years.

**Tests.** 14 engine tests for the connector, the refresh, the monthly job, the upload hook and the schedule, 9 for the rule itself, 4 API tests and 1 screen test. Every mutation I tried is caught, checked against a baseline proven to pass (an earlier run of mine was vacuous because a test was already failing; it was found and redone). A live call to the real endpoint read "christmas lights" as a ramp (Sep–Nov up 1,010%+ in each of the last two years) and "sandals" as a dip (down 39%+), as of Aug 2026.
