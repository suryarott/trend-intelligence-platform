# forecasting-engine

A separate service from `apps/api` and `apps/ingestion-engine` — added
Sprint 11 per [docs/FORECASTING_ENGINE_PLAN.md](../../docs/FORECASTING_ENGINE_PLAN.md).
Its job: turn trend signals, category popularity, and (from Sprint 12)
DataForSEO market data into a per-product/per-category demand signal —
the platform's own trend-detection/relevance pipeline never collected or
forecast actual demand, only relevance and opportunity.

Same architectural pattern as `apps/ingestion-engine`: a separate
Postgres role (`app_forecasting`, migration `0024_forecasting_engine.py`
in `apps/api`), a separate Redis *database index* (`2`, vs. api/worker's
`0` and ingestion-engine's `1`), its own Celery app + beat schedule, and
no runtime HTTP coupling to `apps/api` — it reads/writes Postgres
directly, through a role scoped to exactly the tables it needs (see
`app/db.py`'s own docstring for exactly which).

## What runs today (updated 2026-09-27)

> **Updated 2026-10-25:** not all on Mondays any more. `app/celery_app.py` also runs the market-trend refresh every 6 hours
> (01/07/13/19:00), keyword dynamics on Mondays at 04:00, the seasonal outlook on the 16th at 03:30, and a ping every 5 minutes.
> The table below lists the Monday jobs.

Weekly Celery Beat jobs (`app/celery_app.py`), on Mondays, UTC:

| Time | Job | Writes |
|---|---|---|
| 01:30 | `product_keyword_refresh`: warms the DataForSEO keyword cache for each product | `keyword_search_volume` |
| 02:00 | `category_popularity`: category rollup of trend velocity and search volume | `category_demand_signals` |
| 02:30 | `demand_signal`: the Phase-1 DemandSignal formula (`forecast_rules`, versioned), with the product → category → neutral-prior fallback chain | `product_demand_signals` (live, overwritten) and `demand_signal_snapshots` (append-only, migration 0036) |
| 03:00 | `forecast_outcomes`: for orgs with 8+ weeks of sales, scores each snapshot against actual units sold in the 7 days that followed, after a 2-day settle period | `forecast_outcomes` |

Before 2026-09-27, `forecast_outcomes` was never written. The outcomes job
measured windows from the live row's `computed_at`, and the demand-signal
job had just reset that 30 minutes earlier. The snapshots table fixes this.
`tests/test_forecast_outcomes.py` covers two consecutive weekly cycles.

There is still **no trained model**. DemandSignal is a transparent,
versioned formula. The pooled model and backtesting (Sprints 15–17 in
`docs/FORECASTING_ENGINE_PLAN.md`) wait until outcome history has
accumulated. The 8-week gate is an org-level date-span check. It doesn't
prove complete per-SKU history.

## Why sales data isn't written here

`sales_history` is deliberately SELECT-only for `app_forecasting`
(migration `0024`'s own docstring) — it's written by `apps/api`'s
`POST /sales/upload` endpoint (and, from Sprint 13, the Shopify
connector), never by this service. The forecasting engine is a reader of
sales data, never its origin.

## RLS note for these jobs

`app_forecasting` does **not** have `BYPASSRLS` (same restraint as
`app_ingestion`) — any job that writes `product_demand_signals` or
`forecast_outcomes` across multiple orgs must call `app/db.py::set_tenant`
per org before that org's writes, exactly like every cross-org job in
`apps/api` already has to. A blanket bypass here would be a real
regression against BR-009's defense-in-depth, not a shortcut worth taking.
