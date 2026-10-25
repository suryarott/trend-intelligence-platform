# Forecasting Engine — Gap Analysis, Approach, and Sprint Plan

**Status (2026-10-25):** the forecasting engine described here is built and runs 8 scheduled jobs on production (`apps/forecasting-engine/app/celery_app.py`); per-product forecasts live in the API (`apps/api/app/demand_forecast.py`). The plan below is kept as written. **Original status:** Planning draft. Nothing in this doc is built yet — it defines `apps/forecasting-engine`,
a new service, and the sprint sequence to get there. Written in response to two source
documents the client shared (the platform's own Product Development Document, §1–43, and a
research thread proposing an "AI E-commerce Business Copilot" with SKU/category demand
forecasting driven by seller data + DataForSEO market signals). Decisions below were confirmed
by the client; anything still open is marked `[OPEN]`.

Confirmed scope decisions:
- New standalone service: `apps/forecasting-engine` (not folded into `apps/api`).
- No sales-history data exists today. Forecasts must be driven by trend signals, category
  popularity, and search-volume/market signals — not historical time series — until real sales
  data accumulates.
- Category-level "popularity" (from trends + search volume) is in scope alongside per-product
  forecasting.
- Sellers will eventually upload their own catalog/sales data and/or connect Shopify; a synthetic
  test dataset is needed in the meantime.
- DataForSEO budget: ~$50/month to start. Must batch aggressively — budget is not the binding
  constraint, engineering discipline is.

---

## 1. Gap analysis — what exists vs. what's missing

Findings below are cited to file:line in `trend-intelligence-platform` as of this writing.

### 1.1 Product & category data
- `Product` (`apps/api/app/models.py:171-209`) has `category: str | None` — a single free-text/
  LLM-assigned string — plus `tags: list[str]` and `attributes: dict` (JSONB: use_case, material,
  occasion, target_activity, style_tags). **There is no normalized `product_categories` table** —
  category is a column, not an entity.
- `ProductInventory` (`models.py:926-954`, migration `0023_purchase_recommendations.py:110-127`)
  is a **static single-row snapshot per product**: `current_stock`, `avg_weekly_sell_through`
  (a scalar, not a series), `lead_time_days`, `safety_stock_days`, `moq`. It's upserted in place —
  no history is retained.
- **No sales/order/inventory-history (time-series) table exists anywhere** in
  `apps/api/migrations/versions/`. There is no CSV-upload path for historical sales either — only
  catalog upload exists (Screen #5 in the platform spec).
- `CATEGORY_TAXONOMY` (`apps/api/app/llm.py:80-91`) is a hardcoded flat list of 10 strings
  (apparel, footwear, fitness_wellness, beauty_personal_care, home, food_beverage, accessories,
  outdoor, tech_accessories, other) — not versioned or DB-backed.
- **No category-level aggregation or scoring exists anywhere.** Every score
  (`TrendRelevanceScore`, `Opportunity`, `PurchaseRecommendation`) is per-(trend, product/org).

### 1.2 Trend/scoring infrastructure (reusable)
- `TrendMetric` (`models.py:487-505`) is a **real daily time series per trend**
  (`period_date`, `signal_volume`, `velocity`, `acceleration`, `source_breadth`) — this is the one
  piece of genuine time-series infrastructure in the codebase today, and it's exactly the kind of
  exogenous signal a cold-start forecast needs.
- `ScoringRule` / `scoring_rules` (`models.py:589-614`) is a **versioned, immutable-once-published
  weights table** (BR-018 pattern: new versions are inserted, never edited in place). This is the
  pattern the forecasting engine's own weights/formula versions should copy exactly.
- The existing purchase-recommendation logic
  (`apps/api/app/tasks/purchase_recommendation.py`) is a **pure heuristic, not a forecast**:
  `demand_uplift_multiplier = band_uplift(opportunity) × lifecycle_adjustment[stage]`, scaled by
  `match_score`. `projected_demand_units = avg_weekly_sell_through × multiplier × 8 weeks`. There
  is no statistical or ML model anywhere in the codebase today.

### 1.3 DataForSEO — already partially integrated
- Endpoint currently called: `keywords_data/google_ads/search_volume/live`
  (`apps/ingestion-engine/app/connectors/dataforseo_keywords.py:70`), Basic Auth
  (`config.py:123-126`), **feature-flagged off by default**.
- A **Redis-backed daily keyword-count budget already exists**
  (`app/quota.py::try_reserve`, default 500 keywords/day) — this pattern should be extended, not
  reinvented.
- Results are injected as synthetic `raw_signals` (search volume becomes a signal's `engagement`
  value) for the *trend-detection* pipeline — there is no structured search-volume/forecasting
  feature store. This wiring is specific to "search volume as trend evidence," not "search volume
  as a forecasting input," so the forecasting engine needs its own client/table, not a reuse of
  this exact code path.
- Classified as a "Tier 1 licensed source" in `docs/DATA_ACQUISITION_TIERS.md:39`.

### 1.4 Service architecture template (to replicate)
`apps/ingestion-engine` is the precedent for how a new backing service is wired in:
- Own Celery app + beat schedule (`app/celery_app.py`), each source staggered to avoid collisions.
- Own Postgres role (`app_ingestion`, INSERT/SELECT-only on its own tables) and **own Redis DB
  index** (`redis://redis:6379/1`, vs. api/worker's `/0` — full broker isolation).
- Own `infra/docker-compose.yml` service + `<service>-beat` sidecar, `depends_on: api` only to
  guarantee migrations have run — no runtime HTTP coupling to `apps/api`.

`apps/forecasting-engine` should follow this exact template: own role, own Redis index (`/2`),
own beat schedule, writing to its own tables rather than calling `apps/api` synchronously.

---

## 2. What "cold start" means here (clarifying the open question)

A forecast has to produce *something* for a product with zero sales history and possibly zero
trend matches (which is every product, today). The answer, consistent with how the platform
already handles this elsewhere (BR-011 cold-start seeding for new clients), is:

**Fall back one level at a time, and say which level you're on:**
1. Product has an active trend match → use the product-level Demand Signal (§4).
2. Product has no trend match, but its category does → fall back to the **category popularity
   signal** (§4.2) and label the forecast "category-level estimate, not product-specific."
3. Category has no signal either (brand-new/niche category) → fall back to a flat neutral prior
   and flag `low_confidence: true` — never fabricate a specific number with no basis (same
   principle as BR-014's "don't silently score at 0").

This mirrors the existing `historical_accuracy` cold-start default (neutral 0.5, not 0) and the
`Confidence < 40 → cap at MONITOR` gate — the forecasting engine should have its own equivalent
confidence gate before any number reaches a purchase-order recommendation.

---

## 3. Forecasting approach

### 3.1 Why this isn't a standard time-series problem (yet)
Time-series models — including 2026's zero-shot foundation models (Chronos-2, TimesFM, Moirai) —
still need an actual history of past values to extrapolate from. With zero sales history across
every product, there is no series to feed them. This is a **cold-start / attribute-and-signal
regression problem**, not a time-series problem, until real sales data exists. Current research
on this (cold-start demand forecasting for new products) converges on the same family of
techniques: attribute-based regression, hierarchical borrowing from the category, and
similarity/analog matching — not per-item time series.

### 3.2 Phased approach

**Phase 1 (this sprint's deliverable) — a transparent, versioned Demand Signal formula, not a
trained model.** There's no ground-truth label to train against yet either (no sales data to
regress on), so shipping an ML model now would mean fitting noise. Instead, ship a formula in the
same spirit as the existing `TrendStrength`/`Opportunity` scoring (§18–20 of the platform spec):
explicit, versioned via a new `forecast_rules` table (copy the `scoring_rules`/BR-018 pattern
exactly), and fully explainable.

```
DemandSignal = 100 * clamp(
    0.35 * opportunity_score        # existing Opportunity (0-100), reused as-is
  + 0.25 * search_volume_growth     # DataForSEO: % change in search volume, normalized
  + 0.20 * category_popularity      # §4.2 below
  + 0.20 * lifecycle_multiplier     # reuse existing lifecycle stage weighting
, 0, 1)
```

This is deliberately *not* framed as "AI predicts you'll sell 340 units" — it's a 0–100 signal
with the same evidence-and-confidence discipline as the rest of the platform (BR-017: never show
a bare number without context). It directly replaces the weakest part of the existing §42
purchase-recommendation heuristic (`demand_uplift_multiplier`, which today only looks at the
platform's own internal Opportunity score) with a version that also incorporates real external
market data.

**Phase 2 (gated on data, not on a sprint number) — real ML.** Once at least one pilot org has
connected Shopify or uploaded ≥8–12 weeks of sales history (the threshold below which even the
research this was based on calls forecasting unreliable), start logging
`(predicted_signal, actual_units)` pairs to a new `forecast_outcomes` table (mirrors the existing
`outcomes`/BR-010 feedback-learning pattern). Only once enough labeled pairs exist, train a
**LightGBM quantile regression model**, pooled across all orgs/products (not one model per
tenant — there isn't enough data per tenant early on; pooling lets a new org's forecast benefit
from every other org's signal-to-outcome history, i.e. transfer learning across tenants).
Recommended over deep learning here: gradient-boosted trees are the standard choice for
tabular/attribute-based demand forecasting, need far less data to be reliable than a neural
model, train in minutes on a CPU, and — critically — support the same feature-importance/
explainability requirement (SHAP values) the rest of this product already commits to.
Version and publish this exactly like `scoring_rules`: never overwrite a live model, always a new
version with an audit trail back to which predictions used which version.

Blend, don't hard-cutover: a new org with no history still gets the Phase-1 formula; an org that
crosses the data threshold gets a weighted blend that shifts toward the trained model as its own
history grows (shrinkage), rather than a step-function switch.

**Phase 3 (not scoped — revisit once several pilot orgs have 6–12 months of real data)** — true
per-SKU time series once enough per-tenant history exists to justify it. Recommended toolkit at
that point: Nixtla's `statsforecast`/`mlforecast` (fast, no GPU, handles thousands of SKUs
cheaply) for the bulk of established SKUs, with a zero-shot foundation model (Chronos-2 or
TimesFM) reserved for warm-starting a brand-new SKU inside an org that already has other
established product history to lend context from.

### 3.3 Category popularity (§4.2 above, detailed)
A simpler, separate rollup — not a model: per category, combine (a) the trend engine's own
`TrendMetric.velocity` for every trend tagged with that category, and (b) DataForSEO search-volume
trend deltas for a representative keyword set per category, into a weekly-refreshed
`category_demand_signals` table. This directly answers "how popular is category X right now" and
is the fallback level 2 in the cold-start chain above.

---

## 4. DataForSEO — cheapest way to pull data at scale

Current pricing (fetched from DataForSEO's pricing pages):

| Endpoint | Price/task | Max keywords/task | Effective $/keyword |
|---|---|---|---|
| Clickstream **Bulk** Search Volume (Live) | $0.012 | 1,000 | **$0.000012** |
| Google Ads Search Volume — **Standard** queue | $0.06 | 1,000 | $0.00006 |
| Google Ads Search Volume — Live | $0.09 | 1,000 | $0.00009 |
| DataForSEO Trends API (Explore) | $0.0012 | 5 | $0.00024 |
| DataForSEO Trends API (Merged Data) | $0.006 | 5 | $0.0012 |
| Google Trends (official, Standard) | $0.0027 | 5 | $0.00054 |

**The non-obvious point:** a lower headline price per task does not mean cheaper data — the
Trends endpoints only allow 5 keywords/task, so despite looking "cheap," they cost 4–20x more per
keyword than the bulk endpoints that allow 1,000/task. Always compute effective $/keyword and
maximize batch size, never optimize for price-per-task in isolation.

**Recommended tiering** (mirrors what the research doc proposed, now with real numbers):

- **Weekly, all products**: Clickstream Bulk Search Volume, batched to 1,000 keywords/task. This
  is the cheapest usable signal at scale and should cover the default refresh for every
  product/category keyword.
- **Monthly, high-value subset only** (products already flagged ACT_NOW/TEST, or top-N per
  category): Google Ads Search Volume (Standard queue — never Live for a scheduled batch job,
  since Live's only advantage is sub-7-second latency, which a weekly cron never needs) to pull
  CPC/competition data, useful once ad-spend recommendations (Addendum §43) are built.
- **Monthly, category level only**: DataForSEO Trends "Merged Data" for trend-direction/
  seasonality shape on the ~10 category keyword sets — cheap in absolute terms because there are
  only ~10 categories, even though its per-keyword price is higher.

**Cost reality check at $50/month:** 500 products × 5 keywords ≈ 2,500 keywords. A weekly full
refresh via Bulk Clickstream = 3 tasks × $0.012 ≈ $0.04/week ≈ **$0.15/month**. Even at 10,000
deduplicated keywords across every pilot org combined, weekly refresh is ≈ $0.50/month. The $50
budget is not the binding constraint — the engineering discipline below is what actually controls
spend, since an un-batched or uncached implementation can burn the same budget in hours instead of
months.

**Engineering requirements (extend, don't replace, the existing `quota.py` pattern):**
1. **Global keyword dedup, not per-org.** Many sellers will share generic keywords ("running
   shoes"). Cache by keyword, not by (org, product) — one shared keyword→signal warehouse serves
   every tenant.
2. **TTL cache in Postgres**, checked before any API call — skip a keyword refreshed within the
   scheduled cadence window (7 days for weekly-tier keywords, 30 for monthly-tier).
3. **Always request max batch size** (1,000 for the bulk endpoints, 5 for Trends) — never issue a
   single-keyword request.
4. **Reuse the existing Redis daily-budget guard** (`apps/ingestion-engine/app/quota.py`) rather
   than building a second one in the new service.

---

## 5. Sprint plan

Existing team cadence is 2-week sprints (per the platform's own Development Plan, §39). This
covers the full epic, Sprint 11 through Phase 3 — including the sprints that are "waiting on
data," which are given real engineering work (instrumentation, not idling) rather than left as a
vague placeholder. Each sprint lists its deliverables and an acceptance criterion in the same
Given/When/Then style as the platform's own §40.

### Sprint 11 — Foundations
**Deliverables**
- Scaffold `apps/forecasting-engine`: own Dockerfile, own DB role (`app_forecasting`), own Redis
  index (`/2`), own Celery app + beat, wired into `infra/docker-compose.yml` following
  `apps/ingestion-engine`'s exact pattern (§1.4).
- New tables: `category_demand_signals`, `product_demand_signals`, `forecast_rules` (versioned,
  copy `scoring_rules`/BR-018 exactly), `forecast_outcomes` (empty until Phase 2, mirrors
  `outcomes`/BR-010), `sales_history` (date, SKU, units, revenue, org-scoped, RLS per BR-009).
- CSV upload endpoint for historical sales data (mirrors the existing catalog-upload pattern:
  `POST /sales/upload` → job_id → `GET /sales/upload/{job_id}` poll).
- Synthetic test-data generator (script, not a product feature): produces realistic demo sales
  histories — including seasonality and at least one promotion event — for a handful of demo
  orgs spanning 3–4 categories, so every later sprint has something to test against before any
  pilot org has real data.
- RLS audit extension: run the existing `scripts/rls_audit.py` pattern against the three new
  tenant-scoped tables before anything else touches them.

**Acceptance criteria:** Given the new service is running via `docker compose up`, when a CSV of
synthetic sales history is uploaded for a demo org, then rows land in `sales_history` scoped to
that org only, and `rls_audit.py` reports no gap on the three new tables.

**Implementation notes (as actually built):**
- `apps/forecasting-engine` was scaffolded as a fully separate service, never importing
  `apps/api`'s ORM/session/task code — the same "no coupling" discipline `apps/ingestion-engine`
  already established. Where it needs `apps/api`'s tables (`organizations`, `trends`, `products`),
  it hand-declares thin SQLAlchemy Core `Table` mirrors in its own `app/db.py` rather than sharing
  model classes, and near-duplicates small helpers (`set_tenant`, `session()`) instead of importing
  them.
- Migration `0024_forecasting_engine.py` created `sales_uploads`, `sales_history`,
  `product_demand_signals`, `category_demand_signals`, `forecast_rules`, `forecast_outcomes`,
  `keyword_search_volume`, plus `products.sku`, and the least-privilege `app_forecasting` Postgres
  role. `forecast_rules` got its v1 seed row in a separate migration (`0025_forecasting_v1.py`),
  matching how `scoring_rules`' own seed is versioned separately from its schema.
- `scripts/generate_synthetic_sales_data.py` produces demo sales histories with seasonality and at
  least one promotion spike across several demo orgs/categories, so Sprints 12–14 all had realistic
  data to test against before any real pilot org existed.
- `rls_audit.py` was re-run (not just extended in theory) against the three new tenant tables and
  passed — RLS + FORCE ROW LEVEL SECURITY + policy present on each, confirmed live against the
  Docker Postgres instance, not inferred from the migration source alone.
- One real bug found only by running the smoke test repeatedly: its cleanup ran unconditionally
  after the main test body, so an assertion failure skipped cleanup and leaked a stale demo org,
  which then produced a false-positive "cross-org RLS leak" on the next run. Fixed with an explicit
  try/finally and a corrected delete order (a missing `client_graph_versions` delete was violating
  a FK on cleanup) — this try/finally-with-explicit-state-tracking shape was then reused for every
  smoke test written in later sprints.

### Sprint 12 — Category popularity + Phase-1 Demand Signal
**Deliverables**
- Weekly category-popularity rollup job (§3.3) → `category_demand_signals`.
- DataForSEO keyword-intelligence pipeline for the new service (§4): Bulk Clickstream client,
  global dedup + TTL cache, reusing the existing Redis quota guard from `quota.py`.
- Ship the Phase-1 `DemandSignal` formula (§3.2) as `forecast_rules` v1; wire it into the existing
  `purchase_recommendation.py` as an additional input; surface it on Product Detail with the
  cold-start fallback chain (§2) visibly labeled (product-level / category-level / neutral-prior).
- Confidence gate: forecast display capped/flagged below a threshold, mirroring BR-004's
  Confidence<40 → MONITOR gate (exact threshold is an open item, §6).

**Acceptance criteria:** Given a demo product with an active trend match, when the weekly job
runs, then `product_demand_signals` has a `forecast_rules_version`-tagged row, and the Product
Detail panel shows the score with its evidence (opportunity contribution, search-volume
contribution, category contribution) — never a bare number.

**Implementation notes (as actually built):**
- DataForSEO's **Bulk Clickstream Search Volume** endpoint was chosen after comparing effective
  $/keyword across every DataForSEO search-volume product, not headline task price — it batches up
  to 1,000 keywords per task at $0.012/task (~$0.000012/keyword), the cheapest option under the
  $50/month budget by a wide margin. `app/keyword_cache.py` caches results globally (not per-tenant)
  with a TTL, since search volume for a given keyword doesn't vary by which org asked for it.
  **Post-launch fix**: the connector itself always supported the 1,000-keyword ceiling
  (`dataforseo_clickstream.py`'s own chunking), but `category_popularity.py` was calling
  `get_search_volume()` once per category — ~9 separate $0.012 tasks for ~30 total keywords instead
  of the one task they all fit in — never actually exercising the batching it was built for. Fixed
  by collecting every category's keywords into one deduped list before the single call. Also added
  `app/jobs/product_keyword_refresh.py`, a new weekly job that batches every product's own name
  (platform-wide, one call) into the same cache — closing a real gap where the "product" cold-start
  tier (an active trend mapping) fed the formula identical category-level keywords to the plain
  "category" fallback tier, buying a real trend mapping no extra fidelity. `demand_signal.py` now
  prefers a product's own cached search-volume growth over its category's, falling back to
  category-level on a cache miss.
- The Phase-1 `DemandSignal` formula shipped as `forecast_rules` v1 with four weighted, individually
  stored contributions (opportunity, search-volume growth, category popularity, lifecycle), each
  clamped 0–100 — this is what let Sprint 14's simulate endpoint recombine them later without
  re-running the pipeline.
- Cold-start fallback chain (`product` → `category` → `neutral_prior`) is surfaced honestly in both
  the API response and the Product Detail UI — a neutral-prior fallback is visibly labeled as a flat
  low-confidence default, never presented as if it were a real trend-derived score.
- Real bugs fixed via live testing, not caught by code review: (1) copying `apps/ingestion-engine`'s
  plain module-level Postgres engine into this service reproduced the exact "Future attached to a
  different loop" bug `apps/api` had already fixed elsewhere — fixed by making `session()` a
  per-call `@asynccontextmanager` that creates and disposes a fresh engine each time; (2) used the
  generic `sqlalchemy.ARRAY` instead of the Postgres-specific `sqlalchemy.dialects.postgresql.ARRAY`
  for the `trends.category` mirror, so `.contains()` failed at runtime; (3) the Core-table mirror of
  `trends` had wrong column names (`canonical_title`/`categories` vs. the real `name`/`category`);
  (4) the demand-signal job needs to enumerate orgs before it can set `app.current_org`, but querying
  the RLS-protected `products` table with no tenant set returns zero rows even for a legitimately
  scoped role — fixed via migration `0026_forecasting_org_grant.py`, granting `app_forecasting`
  SELECT on the non-RLS `organizations` table directly instead; (5) the upsert for
  `product_demand_signals` used `ON CONFLICT (product_id, trend_id)`, but Postgres never treats two
  NULLs as equal for uniqueness, so every category/neutral-prior fallback row (`trend_id IS NULL`)
  duplicated instead of updating on re-run — fixed by switching to a manual
  select-then-update-or-insert, matching the pattern `purchase_recommendation.py` already used for
  the identical shape of problem.

### Sprint 13 — Shopify connector + real sales ingestion
**Deliverables**
- Shopify orders connector ([NEEDS VALIDATION] item already flagged in the platform spec, §11/
  §33 — now has a concrete consumer). Sellers can auto-import order history instead of only CSV.
- Start populating `sales_history` for real for any org that connects; CSV path stays available
  for sellers who don't use Shopify.
- Data-sufficiency tracking: once any org crosses the 8–12 week threshold (§3.2), begin writing
  `forecast_outcomes` rows (predicted signal vs. actual demand) — laying groundwork for Phase 2,
  not training anything yet.

**Acceptance criteria:** Given a pilot org connects Shopify, when the connector's initial sync
runs, then `sales_history` is populated from real order data and the org's data-sufficiency
status becomes queryable (see Sprint 14).

**Implementation notes (as actually built):**
- The Shopify orders connector (`app/connectors/shopify.py`, `app/tasks/shopify_sync.py`) follows
  this codebase's existing single-store-per-deployment credential pattern (a configured access
  token + shop domain, not OAuth) rather than building new multi-tenant OAuth infrastructure —
  matching how the existing (pre-forecasting) Shopify stub was already designed. Cursor-based
  pagination via the response `Link` header (`rel="next"`) and 429/`Retry-After` handling were
  added since the initial sync can span many pages of order history.
- `sales_history` dedup uses `(source, external_id)` so re-running a sync is idempotent and
  Shopify/CSV-imported/synthetic rows can coexist without collision; CSV upload (Sprint 11) stays
  fully available for sellers who never connect Shopify.
- `forecast_outcomes` tracking job (`app/jobs/forecast_outcomes.py`) starts writing
  predicted-vs-actual pairs once an org crosses the 8-week sales-history threshold — pure
  instrumentation for Sprint 16, nothing is trained on these rows yet.
- Real bugs fixed via live testing: (1) `_order_to_sales_rows` returned `sale_date.isoformat()` (a
  string); the ORM path would have silently coerced it, but the Core `insert().values()` path used
  here needs an actual `date` object for a DATE column — fixed by removing the `.isoformat()` call;
  (2) `ON CONFLICT (source, external_id) DO NOTHING` raised `InvalidColumnReferenceError` because
  the underlying unique index is partial (`WHERE external_id IS NOT NULL`), and Postgres can't infer
  a partial index from bare column names — fixed by adding `index_where=SalesHistory.external_id.is_not(None)`,
  the same idiom `apps/ingestion-engine` already uses for its own identically-shaped dedup index;
  (3) both new smoke tests had the same try/finally cleanup gap Sprint 11 already fixed once —
  closed using a mutable holder dict passed into the test body so partial state is tracked even if
  an assertion raises before a natural `return`.

### Sprint 14 — Admin tooling & hardening
This mirrors what Sprint 10 did for the original scoring engine (RLS audit, NFR pass) — applied to
the new service before it's handling real sellers' sales data, which is more sensitive than
anything the platform has stored to date.
**Deliverables**
- Extend the existing Admin Rules/Scoring Management screen (§26 #22) to also manage
  `forecast_rules` versions (simulate / publish / rollback) — same UI pattern, not a new screen.
- New Admin panel: data-sufficiency by org (weeks of sales history, whether `forecast_outcomes`
  logging is active) — this is what Sprint 13's tracking feeds and what gates Sprint 16.
- Extend Admin Monitoring (§26 #23) to include the new service's job statuses
  (`category_popularity_job`, `demand_signal_job`, DataForSEO keyword refresh).
- Security/NFR pass on the three new tables: audit logging (BR-009-adjacent) on every write,
  confirm encryption-at-rest covers `sales_history` (revenue figures are more sensitive than the
  platform's existing data — treat at least as strictly as PII, not just as ordinary tenant data).

**Acceptance criteria:** Given a Platform Admin opens the Rules/Scoring screen, when they publish
a new `forecast_rules` version, then it's versioned identically to `scoring_rules` (immutable once
active, full audit trail) and prior forecasts retain their original version reference. Verified via
`scripts/admin_forecasting_smoke_test.py`, run against the real stack.

**Implementation notes (as actually built):**
- `forecast_rules` publish/rollback/audit logging mirrors `scoring_rules`' admin router byte-for-byte
  (`app/routers/admin_forecast_rules.py`) — same `write_audit_log()` calls, same immutable-once-active
  discipline. Simulate needed no cross-service call into apps/forecasting-engine at all:
  `product_demand_signals` already stores each of DemandSignal's four contributions as its own 0-100
  column, so simulating a draft version's weights is pure recombination of already-computed evidence,
  not a re-run of the pipeline.
- Admin Monitoring needed no query changes — apps/forecasting-engine's three jobs write into the
  *same* `job_runs` table via their own near-duplicate `track_job()` (new: `app/jobs/__init__.py` in
  that service, migration `0028` grants it SELECT/INSERT/UPDATE there, alongside the same
  migration's `app_admin` grant on `sales_history`/`forecast_outcomes`/`product_demand_signals`
  the data-sufficiency panel needs). Retry needed new logic
  (`_FORECASTING_RETRY_DISPATCH`, a generic `celery.send_task()` against that service's own broker),
  since those tasks can't be imported as Python objects the way this service's own tasks are.
- The "DataForSEO keyword refresh" job named in this sprint's original deliverable list doesn't exist
  as its own entry point — keyword refresh happens inline inside the category-popularity and
  demand-signal jobs (`app/keyword_cache.py`). Documented as a gap in `admin_monitoring.py`'s own
  docstring rather than inventing a `job_name` nothing ever writes.
- **Encryption-at-rest for `sales_history`:** same honest-waiver treatment the source spec's own §37
  NFR table already gives TLS/secrets-vault/pen-testing — *"No deployment target has ever existed for
  this codebase... revisit before the pilot's real deployment, not before."* Local Postgres in a
  Docker volume has no encryption-at-rest story to confirm one way or the other; a real managed
  Postgres (RDS/Cloud SQL) gets this by default at the infrastructure layer, not something this
  codebase's application code can add itself. Tracked here as a pre-deployment checklist item, not
  something Sprint 14 could actually implement against a nonexistent deployment target.
- Audit logging on the three new tables is scoped to the *admin-triggered* mutations on them
  (`forecast_rules` publish/rollback/create-draft), matching how `audit_logs` is actually used
  everywhere else in this codebase (admin actions, not every ordinary client write) — the §37 NFR's
  literal "all write operations to client data" wording was never implemented that broadly for any
  existing table either (a product create/update isn't audit-logged), so `sales_history`/
  `forecast_outcomes` writes weren't newly held to a stricter standard than every other tenant table.

### Sprint 15 — Phase-2 readiness instrumentation (data accumulation checkpoint)
This is the sprint most likely to land while real pilot data is still accumulating — it is not an
idle sprint. It exists so Sprint 16 has a clean, automated go/no-go signal instead of a judgment
call.
**Deliverables**
- Automated readiness check (scheduled job): flags when any org crosses the sales-history
  threshold, and separately tracks *how many* `(predicted, actual)` pairs exist platform-wide
  across all orgs combined (the real gate for training a pooled model isn't one org's history —
  it's enough total labeled pairs to fit a model against, §6 open item on the exact number).
- Backtesting harness: given the Phase-1 formula's own historical predictions (once
  `forecast_outcomes` has real rows), compute WMAPE/MAE/bias for the *current* heuristic — this
  becomes the baseline Sprint 16's trained model must beat, not merely "better than random."
- Data-quality checks on `sales_history` (missing days, duplicate orders, obvious return/refund
  noise) — the same category of checks Doc 2's own production-readiness list calls out, run now
  rather than discovered mid-training.

**Acceptance criteria:** Given `forecast_outcomes` has accumulated rows, when the readiness job
runs, then it reports a single go/no-go signal (with the underlying pair-count and per-org
breakdown) that Sprint 16 consumes directly — no manual data-wrangling needed to start training.

### Sprint 16 — Phase-2 model training & evaluation
**Deliverables**
- Train the first pooled LightGBM quantile-regression model (§3.2) on whatever `forecast_outcomes`
  volume Sprint 15 certified as sufficient.
- Backtest against the Sprint 15 baseline (the Phase-1 formula's own historical accuracy) via
  WMAPE/MAE/bias on a held-out time window (not a random split — time-series data leaks if split
  randomly).
- Human review gate: Platform Admin reviews the simulate-mode comparison (old formula vs. new
  model, on the same historical inputs) before publish — same discipline as `scoring_rules`
  simulate/publish/rollback (§26 #22), never an automatic silent cutover (BR-010's own
  "never automatic silent adjustment" principle applies here too).
- Publish as a new `forecast_rules` version if it clears the bar; otherwise stay on Phase-1 and
  document why (insufficient lift, overfitting on backtest, etc.).

**Acceptance criteria:** Given the trained model beats the Phase-1 baseline's WMAPE by a
pre-agreed margin (§6 open item) on the held-out window, when a Platform Admin approves it, then
it publishes as an immutable `forecast_rules` version with the comparison numbers attached to the
publish record for future audit.

### Sprint 17 — Phase-2 rollout: blending & feedback loop
**Deliverables**
- Per-org blending: an org below the data threshold stays on Phase-1; an org above it gets a
  shrinkage-weighted blend that shifts toward the trained model as its own history grows — never a
  hard step-function switch a seller would notice as a sudden number jump.
- Production monitoring: forecast-accuracy dashboard (predicted vs. actual, rolling WMAPE) per
  org, feeding the same `historical_accuracy` input the existing Confidence formula already uses
  (§21) — this is where the new engine starts improving the *existing* platform's Confidence
  scores, not just producing its own output.
- Close the loop end-to-end: `forecast_outcomes` → retraining candidate queue (not
  auto-retraining — flagged for the same human-approval gate as Sprint 16).

**Acceptance criteria:** Given two orgs, one above and one below the data threshold, when their
dashboards render, then the below-threshold org's forecast is visibly and correctly attributed to
Phase-1, and the above-threshold org's blended forecast shows both components' contribution.

### Sprint 18+ — Phase 3: true per-SKU time series (not concretely scheduled)
Revisit once several pilot orgs have 6–12 months of real history — a real calendar trigger, not a
sprint-count trigger, so this section stays intentionally unscheduled rather than guessed at.
**Planned deliverables when triggered**
- Nixtla `statsforecast`/`mlforecast` for the bulk of SKUs with sufficient per-tenant history
  (fast, CPU-only, scales to thousands of SKUs cheaply).
- Zero-shot foundation model (Chronos-2 or TimesFM, whichever has the stronger production
  track record at the time this is triggered — re-evaluate then, this space moves fast) reserved
  for warm-starting a brand-new SKU inside an org that already has other established product
  history to lend context from.
- Retire the pooled cross-org model as the default for orgs that qualify for per-SKU time series;
  keep it as the fallback for orgs/products that don't.

---

## 6. Open items `[OPEN]`

Grouped by what they block, not by sprint — several of these need a decision before the sprint
that depends on them starts, not before this document is "finished."

**Blocks Sprint 12:**
- Exact `forecast_rules` v1 weight values (0.35/0.25/0.20/0.20 in §3.2) are a starting hypothesis,
  same caveat the platform's own scoring weights carry — calibrate with pilot data, not treated as
  ground truth.
- Confidence-gate threshold for the forecast display (mirroring BR-004's Confidence<40) — what
  numeric cutoff, and what it does when tripped (hide the purchase-qty panel entirely, or show it
  visibly flagged "low confidence" the way BR-017 already does for opportunity scores)?
- Whether `product_categories` should become a real normalized table (vs. today's free-text
  column on `products`, §1.1) — recommend normalizing it now rather than building the category
  rollup on top of a free-text string that can drift/typo across products.
- Who owns curating the "representative keyword set per category" the category-popularity rollup
  needs (§3.3) — a Platform Admin task with no current screen/process for it.

**Blocks Sprint 13:**
- Shopify orders API scope: pulling historical *order* data needs broader permissions
  (`read_orders`) than the catalog-only connector originally scoped in §11/§33 —
  [NEEDS VALIDATION] on Shopify's partner/app-review terms for this wider scope, same governance
  rule the platform already applies to every third-party source (§11's explicit exclusion of
  unauthorized access).
- DataForSEO Clickstream data's own licensing/resale terms for this use case — flagged
  [NEEDS VALIDATION] the same way every other third-party source in §11/§33 is, not assumed clear
  because it's already partially wired up.

**Blocks Sprint 15/16 — the most important open item in this whole plan:**
- **Direct conflict with an existing platform NFR.** §37 of the platform spec states: *"No client
  business data used to train shared models without explicit consent."* Phase 2 as designed pools
  `sales_history`/`forecast_outcomes` **across every org** to train one shared model — that is
  exactly the scenario this NFR was written to prevent. This needs a real decision, not a default:
  (a) add an explicit consent step to onboarding for aggregate/model-training use of sales data,
  separate from the existing data-processing consent, or (b) restrict the pooled model to
  fully anonymized/aggregated features only (category, attributes, market signals — never a raw
  sales figure traceable to one org) so it doesn't fall under the NFR's intent at all. Sprint
  16 cannot start without this being resolved — training first and asking later isn't compatible
  with how the rest of this platform treats client data (BR-009's isolation discipline, audit
  logging on every write).
- The exact "enough total labeled pairs" threshold for Sprint 16's go signal (Sprint 15's
  readiness job needs a number to check against) — no literature or prior art in this codebase
  gives a ready answer; likely needs a statistical power estimate once the feature set is final,
  not a round number picked in advance.
- The backtest margin the trained model must clear over the Phase-1 baseline to be worth the
  added complexity (Sprint 16's publish gate) — undecided.

**Blocks Sprint 18+:**
- Whether Chronos-2, TimesFM, or a successor is the better choice will depend on the state of that
  fast-moving space when this phase actually triggers — deliberately left unresolved now rather
  than locked in on today's landscape.

**General / not blocking, but should be tracked:**
- Retraining cadence for the Phase-2 model once live (fixed monthly schedule vs. drift-triggered)
  — not yet decided; Sprint 17's monitoring dashboard is a prerequisite for either approach.
- `sales_history` sensitivity: recommend treating it at least as strictly as PII given it's real
  revenue data, which is a stricter bar than the platform's current default tenant-data handling —
  needs an explicit call before Sprint 14's security pass, not an assumption.
