# Pilot plan: 3 to 5 small brands, 14 days each

> **Updated 2026-10-25** (`docs/PILOT_READINESS_REPORT.md`): production now holds **46 live trends** (not 3), the alarm email
> subscription is **confirmed**, and **team invites are built** (with role changes and removal on the Team page). Open before day 0:
> the Clerk production instance, the Apify limit, and the categories and brands (section 10).

Written 2026-10-09. It replaces the success targets in `docs/PILOT_RUNBOOK.md` (which stays as the operator's troubleshooting guide) because production
cannot measure them yet. Status: **ready to start the day the open items in section 9 are closed.** The decisions that are yours are in section 10.

## 1. What the pilot has to answer

Not "is the scoring right" in the abstract. Three plain questions, asked of a brand that sells 10 to 60 products:

1. **Is what we tell them correct?** Searches rising next to their products, Amazon listings selling fast, what buyers say about the kind of product, where their prices
   sit, how much to reorder.
2. **Do they use it?** In the first week and again in the second.
3. **Would they pay for it, and how much?**

## 2. Why the old targets are replaced (evidence, production, 2026-10-09)

The runbook judges the pilot on Precision@10 (the share of a brand's ten best opportunities that it rates accurate) and adoption (the share of opportunities it acts on).
Both need opportunities. Production holds **3 validated trends** in total; each of the four client organizations has 1 to 2 opportunities, **all marked IGNORE**; there are
**0 opportunity ratings**. The trend engine finds trends in the signals collected for clients' own search phrases, so the market it can see is small. A 15-product test client
matched 9 of its products to trends and got 2 opportunities (`docs/PIPELINE_TEST_REPORT_2026-10-07.md`).

So Precision@10 and adoption stay on the Pilot Metrics screen (they will mean something if the trend corpus grows), but the pilot is judged on section 5.

## 3. Who

- **3 to 5 brands, 1 to 2 categories.** More brands than that cannot be looked after by hand, and fewer than 3 cannot tell one brand's habits from the product's.
- **Fit.** Sells on Amazon US or Shopify; 10 to 60 products; a sales export (CSV) with at least 26 weeks of history, so the buy list and forecast have something to learn from;
  one named person who will spend about 30 minutes a week and talk to us three times.
- **Categories, recommended from the evidence:** **fitness / sporting goods** and **pet supplies**.
  Sporting goods has the most evidence: 8 of the 10 products in the competitor-price check were sporting or outdoor goods and every one returned 40 or more priced offers in the US
  (`docs/COMPETITOR_PRICING_PHASE0.md`), and the trends that exist today are in footwear and fitness and wellness. Pet supplies has less: it was one of the five categories in the full
  upload test and the one product whose buyer reviews were read end to end (a dog bed), but **no pet product has had a competitor-price check yet**, so run one on the pilot brands' pet phrases
  before day 0 (about $0.02 for ten). Tech accessories is the fallback. This is a recommendation; the choice is yours.
- **US only.** Every collector is US (`docs/NEXT_MARKETS.md`). A UK or Indian brand is a different project.

## 4. What it costs

Measured, not guessed (`docs/PIPELINE_TEST_REPORT_2026-10-07.md`, the Amazon and sentiment probes):

| Item | Cost |
|---|---|
| Onboarding one brand (upload, then the analysis) | about $0.40 to $0.60 with warm caches; $1.10 to $1.70 for brand-new products |
| Weekly price checks | $0.002 a product a week |
| Amazon snapshots | $0.003 a phrase about every 6 days |
| Google Trends | $0.011 a phrase when asked |
| Buyer reviews (off until the Admin switch is turned on) | about $0.20 a phrase a month |
| Social data (Apify) | the larger and less predictable part: $3.01 of Apify spend over the 10 days of the four test runs, including the daily scheduled pulls |

For five brands of 15 products the first fortnight should cost roughly **$10 to $25** (an estimate built from the lines above, not a measurement), most of it Apify. The Apify account limit is **$19 and $5.91 is used this cycle**, so it must be
raised to the planned $49 before the cohort starts. Stop rule in section 8.

## 5. What we measure, and how (all from records that already exist)

Admin → Pilot Metrics shows, per brand, for the last 7, 14, 30 or 90 days (`GET /admin/pilot-metrics/activity`): products, time to the first finished analysis, analyses, prices followed,
market changes and demand signals found for them, "things they did" (a product followed, a change or signal acknowledged, a buy-list line overridden, a research report run,
an opportunity rated) and when they last did one. **Looking at a page leaves no record**, so a brand that only reads shows as quiet: the interviews cover that.

| Measure | Target (an assumption to test) | Where it comes from |
|---|---|---|
| Activation | every brand has a finished analysis within 24 hours of the onboarding call | Pilot Metrics: first analysis |
| Time to first value | under 30 minutes from upload to the first screen | Pilot Metrics: first analysis |
| Use in week 1 and week 2 | at least 2 "things they did" a week, in both weeks, for at least 3 of 5 brands | Pilot Metrics: things they did |
| Data coverage | at least 90% of a brand's products have a search volume, a social rank and a forecast; at least 70% have a price comparison | the Analysis panel and the Pricing screen |
| Correctness | no wrong number found by a brand that we cannot explain | interview question; every report goes in section 7 |
| Buy list vs reality | the first scored weeks of forecasts against actual sales, reported as found | Admin → Outcomes. A forecast week is scored only when it is over, two more days have passed **and the brand's sales data reaches the end of that week** (checked in `app/outcome_ledger.py` and on production 2026-10-09: both clients' sales end on 4 October, so nothing newer can be scored). A brand that uploads once is never scored, so the Day 7 and Day 14 calls ask for a fresh sales export. Forecasts are saved each Monday; with a Day 0 early in the week the first forecast week is over by about Day 12 and scored two days later, so by Day 14 expect at most one week; the real scoring comes after the pilot |
| Willingness to pay | at least 3 of 5 say they would pay, and name a price | interview, tracked outside the app |

**Decision at day 14:** continue if at least 3 of 5 brands used it in both weeks and would pay. If fewer used it, the interviews say whether the cause is the product or the onboarding.
With 3 to 5 brands none of this is statistics: it is a structured conversation backed by counts.

## 6. The fortnight

| When | What |
|---|---|
| Day -3 | Section 9 closed. Test the whole path once with the "ZZ Pipeline Test" client's data. |
| Day 0 | 45-minute call. They sign up; upload the sales export, then the catalogue (the analysis starts by itself); we walk through Discover, Buy List, Pricing and Reports; they follow prices for their top 5 products and set one alert rule. First results in about 10 minutes. |
| Day 1 | We check Pilot Metrics and the Analysis panel: did it finish, are any products missing a search volume or a forecast. |
| Day 3 | 15-minute call: what did you look at, what was wrong, what is missing. |
| Day 7 | 30-minute interview with the questions in section 7, and a fresh sales export (everything since Day 0) so the first forecast weeks can be scored. |
| Day 14 | 30-minute interview, then the willingness-to-pay question and a price; one more fresh sales export. |

## 7. Questions, and where wrong numbers go

Ask each brand, in this order: *What did you do with the product this week? Which screen did you open first? Which number did you not trust, and why? What did you learn that you did
not know? Did anything save you time or money? What is missing? Would you pay for this, and what would you pay?* Write every wrong number they report in a list with the product, the screen, the
number shown and what they say is true. Each is investigated before the next partner starts.

## 8. Operating it

**Each day (10 minutes):** Admin → Monitoring (open alerts, the price data tile, anything overdue), Pilot Metrics (who has done something), Admin → Sources (the switches).
**Stop and pause the analysis switch if:** Apify spend passes the planned total, a brand reports another brand's data (this should be structurally impossible; check the RLS audit scripts), a collector
runs away (the daily summary email shows it), or a brand asks us to stop. Pausing the Upload analysis switch refuses new runs for everyone and a run already going finishes.
**Data:** each brand's data is isolated by row-level security. Sales data is not used to train anything shared without the written consent policy of BR-010. Reviews are counted and their text deleted.
Tell each brand this on the first call, in writing, and that the pilot is free and carries no service promise.

## 9. Before the first brand (status checked 2026-10-09)

| Item | Status |
|---|---|
| Production healthy, on the newest release | **Done 2026-10-09**: server and web on `e8250ab` (phase 2 pricing, buyer sentiment, OpenRouter fix), migrations 0064 and 0065 applied, CI green |
| Real sign-in (Clerk), `ENVIRONMENT=production`, dev logins closed | Dev logins closed (an empty `POST /auth/dev-login` answers 422, the handler 404s). **Open: sign-in still runs on a Clerk development instance** (`docs/PILOT_RELEASE_CHECKLIST.md` §2) |
| Interactive API docs closed in production | **Done and live**: `/docs`, `/redoc` and `/openapi.json` return 404 (they listed all 102 routes) |
| Paid model and backup | **Done**: Gemini answers; OpenRouter answered HTTP 200 |
| Email delivery (alert and digest emails) | **Done**: the first batch alert was emailed |
| One active scoring rule | **Done**: v3 |
| Database backups and server alarms | **Done**: backups 7 days (restore drill passed 2026-10-25), 7 alarms healthy, email subscription confirmed |
| Apify limit raised to the budget | **Open (yours)**: $19 limit, $5.91 used |
| Real brand sign-ups end to end | **Open**: one dry run with a new sign-up on production before day 0 |
| Team invites | **Built** (2026-10-23): invites by one-time link; since 2026-10-25 admins can also change roles, remove and restore members |

## 10. What I need from you

1. Which 1 to 2 categories, and which 3 to 5 brands (names or a shortlist).
2. A yes to raise the Apify limit to $49 (it is your account).
3. Click the AWS alarm confirmation link (or tell me the address to change).
4. Whether the pilot is free (assumed) and whether you want a written one-page agreement; I can draft it.
