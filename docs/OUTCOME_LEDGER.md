# Outcome ledger: knowing whether the forecasts and recommendations are any good

Added 2026-10-06 (migration 0057). The foundation for improving the product from real results instead of opinion.

## The idea

Every Monday the platform keeps, **exactly as given**, two things for each client product:

1. its **unit forecast** for the next weeks (with the range, the plain-average yardstick and the code version that made it);
2. its **restock recommendation** (quantity, risk, the weekly rate used and where it came from, stock, lead time, scoring rules version).

Once what they were about has happened, each is **scored once** against what really sold. Scores are never revised (a later
upload or a changed rule cannot rewrite history). The app role can only read and insert these tables: `UPDATE` and `DELETE`
are revoked (`tests/test_outcome_ledger.py` proves it; migration 0057 explains why a plain `GRANT` is not enough here).
Deleting a product keeps its rows with the product link cleared (migration 0087; before, they cascaded away, so a client could clean the
Scorecard by deleting the products we were wrong about). Unlinked rows that were not scored yet are never scored and are not counted as waiting.

| Table | Written | Scored when | Holds |
|---|---|---|---|
| `product_forecasts` (existing, +4 columns) | Monday job | n/a | the forecast weeks, `naive_units` (plain average), `engine_version`, `basis` (`own` or `early`), `step` (weeks after the data) |
| `forecast_week_outcomes` | daily job | the week is over, its sales have settled (2 days) **and** the client's data reaches the end of the week (every sales source still in use: a CSV that stops on Wednesday holds back a Shopify feed that runs to today; a source silent for 42 days has stopped and is ignored) | forecast, range, plain-average forecast, actual, miss, in range? |
| `purchase_recommendation_snapshots` | Monday job | n/a | the recommendation and everything it was based on |
| `purchase_recommendation_outcomes` | daily job | the days the order had to cover are over (lead time + cover window, so about 12 weeks) | units sold, units needed, verdict |

"The client's data reaches the end of the week" matters: a week the file never covered is **not** scored as "nothing sold".

## How a recommendation is judged

`needed = max(0, sold over the covered days + safety stock − stock on hand then − units already on order then)` (on order since migration 0086) (the same formula the override scoring uses,
`app/outcomes.py::needed_units`). Verdict (`recommendation_verdict`):

- `too_little`: the quantity was more than 20% short of the need (true even if the product also ran out);
- `unclear`: the product ran out during the period, so what sold understates the need and "right" or "too much" cannot be told;
- `too_much`: above the need by more than 20% **and** more than one MOQ (quantities are rounded up to the MOQ);
- `right_sized`: otherwise.

The share "about right" leaves `unclear` ones out, and two more kinds are set aside when pooling (the ledger keeps every row;
`app/outcomes.py::judged_decisions`, reported as `repeats` and `stale_stock`):

- **repeats:** each Monday restates the advice, but the client places one order, not twelve. Per product, a Monday whose days start
  before an earlier counted one's days are over is the same decision again, so it is not counted a second time.
- **stale stock:** a recommendation made on a stock count more than 7 days old (`stock_as_of` kept on the snapshot since migration
  0087) is judged against a number that was already wrong, so it gets no verdict. Older snapshots with no date are kept.

Forecast weeks the product was out of stock on 5 or more days are left out of the pooled forecast figures, reading the stockouts as
they are now, so one the client enters after the week was scored still counts. A quantity of 0 with no need is right-sized; 0 with a need is too little.

## What reads it

- **Client:** Buy List → Forecast accuracy → **Scorecard** (typical miss against the plain average, whether the 80% range holds about 80%
  of the time, accuracy by weeks ahead, share of recommendations about right, units short and over, sales rate against typed rate).
  Before anything is scored it says what is saved and when the first results arrive.
- **Admin:** Pilot Metrics → **Forecast and recommendation outcomes**: pooled, per client, by forecast-code version (`ENGINE_VERSION`
  in `app/demand_forecast.py`) and by scoring-rules version. **Compare v3 with v3.1 here before publishing v3.1.**

## Starting values to confirm on real pilot data

All are in one place each, flagged `[ASSUMPTION]` in the code. Change them from outcomes, not from opinion.

| Value | Where | Starting value |
|---|---|---|
| right-sized tolerance | `app/outcomes.py` | 20% |
| settle days before scoring | `app/outcomes.py` | 2 |
| range target | `app/outcomes.py` | 80% (range is the 10th to 90th percentile) |
| forecast range widening | `app/demand_forecast.py::RANGE_INFLATION` | 1.2 (calibrated on crafted series; recheck on real ones) |
| a method must beat the plain average by | `app/demand_forecast.py::MIN_GAIN` | 3% |
| early read level and range | `app/demand_forecast.py` | median of 6 weeks, t-based range (measured to be conservative for steady products) |
| surge thresholds | `app/demand_sensing.py` | 1.5x normal, +10 units, 3 sigma; search score 65, +30% in 4 weeks, ahead of last year |
| stockout suggestion | `app/stockout_detect.py` | 7+ days with no sales in a product selling 1+ a day, sales back after |

## Limits, stated plainly

- A recommendation is judged against **what turned out to be needed**, not against what the client actually ordered (we only know
  the client's own number when they change the quantity on the Buy List; those are scored in "Your changes").
- "Needed" comes from sales, not from real stock levels over time. A stockout the client did not record leaves the verdict as it is.
- Early reads are saved and scored like any forecast (`basis = early`), so how good a rough read really is gets measured.
- **Not covered yet:** whether a trend we flagged as an opportunity kept rising (the pilot's precision@10 still comes from client
  ratings), and automatic stockout detection from stock snapshots. A launch-curve ("look-alike") forecast for new products needs
  launch dates, which a sales file cannot give; only a reference to similar products is shown (`app/lookalikes.py`).
- Pooled figures are computed in Python over the last 26 weeks (52 for recommendations); fine for hundreds of products per client,
  switch to SQL `GROUP BY` if a client ever has thousands.
