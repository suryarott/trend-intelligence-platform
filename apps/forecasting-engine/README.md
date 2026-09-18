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

## What's here in Sprint 11 (foundations only)

- `app/db.py` — thin Core table definitions for the tables this role can
  read (trends, trend_metrics, trend_relevance_scores, opportunities,
  trend_product_mapping, products, forecast_rules, sales_history) and
  write (product_demand_signals, category_demand_signals,
  forecast_outcomes). No forecasting math reads or writes any of these
  yet.
- `app/celery_app.py` / `app/tasks.py` — a real worker + beat schedule,
  but only running a `ping` smoke-test task. Sprint 12 replaces this with
  the weekly category-popularity rollup and the Phase-1 Demand Signal job.
- `app/quota.py` — copied from `apps/ingestion-engine`'s identical module,
  ahead of Sprint 12's DataForSEO client needing it.

**No forecasting model exists yet.** Sprint 12 ships a transparent,
versioned formula (not ML — there's no sales-history label to train
against until Sprint 13's Shopify connector and Sprint 15's readiness
checkpoint). See the plan doc's §3 for the full phased approach and why
this isn't a standard time-series problem yet.

## Why sales data isn't written here

`sales_history` is deliberately SELECT-only for `app_forecasting`
(migration `0024`'s own docstring) — it's written by `apps/api`'s
`POST /sales/upload` endpoint (and, from Sprint 13, the Shopify
connector), never by this service. The forecasting engine is a reader of
sales data, never its origin.

## RLS note for whoever writes Sprint 12's jobs

`app_forecasting` does **not** have `BYPASSRLS` (same restraint as
`app_ingestion`) — any job that writes `product_demand_signals` or
`forecast_outcomes` across multiple orgs must call `app/db.py::set_tenant`
per org before that org's writes, exactly like every cross-org job in
`apps/api` already has to. A blanket bypass here would be a real
regression against BR-009's defense-in-depth, not a shortcut worth taking.
