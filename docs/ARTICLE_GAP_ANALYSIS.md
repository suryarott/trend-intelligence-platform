# Article gap analysis: "Ecommerce Demand Forecasting" (LatentView)

Source: https://www.latentview.com/blog/ecommerce-demand-forecasting/ . Compared with the product on 2026-10-05.
Direction from the owner: "our product should look like this".

## How the article and our product differ

The article describes an **enterprise forecasting platform**: a unit forecast for every SKU, day and channel,
built from 24 months of order history, with accuracy tracking and a weekly purchasing workflow.

Our product is a **trend-intelligence platform** for small and mid-size brands: it reads outside signals
(Google search interest, news, social, competitor prices), turns them into opportunities and a restock
suggestion, and explains why. It already covers the article's "external signals" and "demand sensing"
half well. The half it lacks is the one the article treats as the foundation: **a baseline forecast from the
client's own sales, with an accuracy score**.

The article's own advice on a cold start (new products, little history) is what we already do: borrow from
the category and from outside signals. So the honest shape for us is: *start from trend signals, and graduate
to a forecast from the client's own sales as that data arrives.* Both halves together are the product.

## Capability by capability

| Article says a good product has | We have today | Gap |
|---|---|---|
| **Order history per SKU, day and channel** | `sales_history` table: date, SKU, units, revenue, discount, channel. CSV upload and a Shopify sync (built, off) | Works, but see the first finding below |
| **A unit forecast with a range** (confidence intervals) | Built 2026-10-05: 12 weeks of units per product with a range, on the product page | **Built** (needs 12+ weeks of sales) |
| **Backtest on held-out data; report MAPE, bias, WMAPE** | Built 2026-10-05: rolling-origin backtest per product; WMAPE, MAPE and bias on the product page and the Forecast accuracy tab | **Built** |
| **Start with a naive baseline, then prove complexity adds value** (FVA) | Built: the 4-week average is the baseline; another method is used only if it beats it by 3% on unseen weeks, and the screen says by how much | **Built** |
| **Demand decomposition: baseline vs promotion uplift** | Built: `promo` column; promotion weeks set apart and the uplift reported; trend push shown apart from the normal rate | **Built** (channel-level split not built) |
| **Stockout history, so a stockout is not read as low demand** | Built: out-of-stock periods are put back to the normal rate; probable ones are suggested from gaps in sales for one-click confirmation (2026-10-06) | **Built** (no detection from stock levels) |
| **Returns** (25 to 40% in apparel) | Built: `returns` column; returns come off the demand | **Built** |
| **Multi-channel view and cannibalisation** | Channel is stored; nothing uses it | Partial |
| **Lead times, safety stock, MOQ** | Yes: lead time, safety days and MOQ per product; lead-time-aware order quantity built (off until scoring rule v3.1 is published) | Have |
| **Search trends as a leading indicator** | Yes: Google Trends curve per product, market-trend score, rising related queries | Have |
| **Social, news, viral signals** | News feed, Apify social collectors, trend detection with lifecycle stages | Have (social still thin, see the Apify probe) |
| **Competitor pricing and assortment** | Yes: market price band, closest matches, history (US live; UK, India, Germany measured) | Have |
| **Demand sensing alerts for viral spikes** | Built 2026-10-06: daily events on the client's own products (selling faster, searches rising, trend accelerating), shown in the app and sent through the client's own alert rule | **Built** |
| **New-product cold start** | Built 2026-10-06: an early read from 3 weeks of sales (rough, labelled, scored over time) beside the client's similar products. Built 2026-11-26: a launch date per product and a launch-curve look-alike forecast from the client's similar launches, before the first sale (rough, scored, not used for quantities yet). Fallback chain and market ideas as before | **Built** (quantities wait on the ledger) |
| **Explainability for planner trust** | Every opportunity carries evidence, risks and a next step | Have, a strength |
| **Weekly purchase-order output** | Built: `/buy-list`, most urgent first, last day to order, why, CSV download | **Built** |
| **Planner overrides and their value** | Built: change a quantity with a required reason; later scored against what was needed (Your changes tab) | **Built** |
| **Forecast vs actual reconciliation report** | Built: the Monday job saves forecasts; the Forecast accuracy tab sets each past week beside what sold (fills in as weeks pass) | **Built** |
| **Weather, macro indicators** | None | Skip for now: low value for our clients |
| **S&OP scenarios, finance working-capital view** | None | Later |

## The most important finding (verified in the code) - fixed 2026-10-05

Status: slices 1, 1b, 2, 3 and 4 below are built and tested locally (not yet deployed). The restock rate now comes from sales when
nothing is typed, and for every client once scoring rule v3.1 is published. Added 2026-10-06: demand-sensing events on the client's
own products, suggested stockouts, an early read plus similar-products reference for new products, and the outcome ledger that scores
every forecast and recommendation against what happened (`docs/OUTCOME_LEDGER.md`). Added 2026-11-26: launch dates and a launch-curve
look-alike forecast for new products (`app/launch_forecast.py`). Not built: a model trained on pooled outcomes (slice 5, needs real
client data).

**The restock quantity does not use the client's sales history.** The sales rate it multiplies
(`avg_weekly_sell_through`) is a number the client types in or uploads in the catalogue sheet.
Uploaded sales and Shopify orders are used only to count weeks of data and to record a weekly outcome. So a
client who uploads a year of orders still gets a restock suggestion based on a figure they typed. This is
the single gap that matters most, and it is also the article's central point ("data plumbing eats the
budget", "in-sample accuracy is meaningless").

## Proposed order of work

| # | Slice | What the client gets | Effort | Needs |
|---|---|---|---|---|
| 1 | **A baseline forecast from their own sales** | Next 4 to 12 weeks of units per product with a range; the restock sales rate computed from their orders (labelled "from your sales") instead of typed; a plain naive baseline | 3 to 4 days | 12+ weeks of sales; below that the product keeps today's behaviour |
| 1b | **Accuracy, honestly** | Backtest on the last 8 to 12 weeks held out: MAPE, bias and "better than a naive guess?" per product and overall | included in 1 | same |
| 2 | **Trend uplift on top of the baseline** | Baseline vs trend-adjusted, shown separately (the article's uplift separation), using the Google Trends score we already have | 2 to 3 days | slice 1 |
| 3 | **Fix the data the forecast reads** | Stockout days (so they are not read as low demand), returns, promotion flag; channel view | 2 to 3 days | slice 1 |
| 4 | **Close the loop to a decision** | A weekly buy list (what to order, how many, order-by date from lead time, why), CSV export, quantity override with a reason, and tracking whether overrides helped | about 4 days | slices 1 and 2 |
| 5 | **Later** | A pooled machine-learning model once enough outcomes exist (already planned), multi-location, finance view | not scheduled | real client data |

Skipped on purpose: weather and macro data, multi-warehouse positioning, and machine learning before a
baseline exists (the article itself says a naive baseline often beats a poorly trained model).

## About the article's numbers

LatentView sells consulting. Figures such as "65% fewer lost sales", "$81 million in additional orders" and
"58% of brands below 80% accuracy" are marketing claims with no sources shown. They are fine as framing in
a conversation. Do not quote them on our own site or to investors without finding the primary source.
The method advice (naive baseline first, backtest on held-out data, build for the decision) is sound
and independent of those numbers.

## Open question for the owner

Do the first pilot clients have 12 or more weeks of sales history they can upload (CSV or Shopify)?
Slices 1 to 4 depend on it. If they do not, slice 1 still ships but stays dormant for them, and the near-term
value is in slice 4's buy list built on the restock logic that exists today.
