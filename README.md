# Trend Intelligence Platform

B2B decision layer for trend-sensitive product brands — catalog-aware trend
relevance, explainable recommendations (ACT NOW / TEST / MARKET / MONITOR /
IGNORE).

Architecture, stack, and deployment plan: see the published "Building the
Decision Layer" doc (linked in project notes). Full product spec: see
`Market_Trend_Intelligence_Product_Development_Document.pdf` one level up
from this repo.

## Structure

- `apps/web` — Next.js 14 app (client + admin UI, role-gated routes)
- `apps/api` — FastAPI backend (REST API + Celery worker/beat)
- `infra` — docker-compose for local dev, Render service definitions

## Local development

**Prerequisites:** Docker Desktop, with the WSL2 backend enabled (`wsl --install`
in an admin PowerShell, restart, then install Docker Desktop and enable
*Settings → General → Use the WSL 2 based engine*).

```
cp apps/api/.env.example apps/api/.env   # already done for this local copy — real secrets go here, not in .env.example
cd infra
docker compose up
```

This brings up:
- **postgres** — `pgvector/pgvector:pg16`, exposed on `5432`
- **redis** — exposed on `6379`
- **api** — runs `alembic upgrade head` on every boot, then serves FastAPI on `8000`
- **worker** — Celery, connected to Redis as broker/backend

The web app is run separately (`cd apps/web && npm install && npm run dev`)
so frontend iteration doesn't require a container rebuild.

Verify it's healthy:

```
curl http://localhost:8000/health
```

### Two Postgres roles, on purpose

The API and worker connect as `app_user` — a non-superuser role the first
migration creates — never as the `postgres` superuser. Row-level security
(BR-009) does nothing against a superuser or a table owner; they bypass it
by default regardless of policy. Migrations still run as `postgres`
(`DATABASE_URL_ADMIN`) because creating extensions, roles, and RLS policies
needs elevated privileges. Both roles are wired in `infra/docker-compose.yml`
and `apps/api/app/config.py`; the split is documented in
`apps/api/migrations/versions/0001_initial.py`.

To prove isolation actually holds, not just that a policy exists:

```
docker compose exec api python -m scripts.rls_smoke_test
```

It creates two organizations, confirms org A's connection can only read its
own `users` row, and confirms a cross-org `INSERT` under org A's context is
rejected by the `WITH CHECK` clause — not just filtered from a `SELECT`.

### Auth

Real Clerk verification (`app/auth/identity.py::verify_clerk_token`) is
written but not yet exercised end-to-end — there's no live Clerk
application, so `CLERK_ISSUER` is unset and that path returns 503 rather
than silently accepting anything. Set `CLERK_ISSUER` to your Clerk Frontend
API URL once an app exists to switch it on; nothing else in the auth layer
needs to change.

Until then, `environment == "local"` accepts a **dev identity token**
instead — a stand-in for Clerk's hosted sign-in, hard-gated to local (every
function that issues or accepts one 404s outside it):

```
curl -X POST http://localhost:8000/auth/dev-login -H "Content-Type: application/json" -d "{\"email\":\"you@example.com\"}"
# -> {"identity_token": "..."}

curl -X POST http://localhost:8000/auth/signup -H "Authorization: Bearer <identity_token>" -H "Content-Type: application/json" -d "{\"organization_name\":\"Test Co\"}"
# -> {"access_token": "...", "organization_id": "...", "role": "client_admin"}

curl http://localhost:8000/auth/me -H "Authorization: Bearer <access_token>"
```

The `access_token` returned by signup/login is our own short-lived session
JWT (`app/auth/session.py`) — it carries `org_id` + `role` directly
(§25.6), separate from whatever proved the caller's identity. Every other
endpoint depends on `get_current_user` (`app/auth/dependencies.py`), which
decodes that token and calls `set_tenant()` before the route handler runs.

Login has to find a user's row *before* it knows their org — RLS as
originally written would make that impossible (see
`migrations/versions/0002_users_self_lookup.py`), so `users` carries a
narrow second policy clause: a row is visible if it's in your current org,
**or** if its `external_auth_id` matches your own verified identity. That
second clause can only ever resolve one row — the caller's own — since
`external_auth_id` is set server-side from a checked token claim, never
client input.

Prove the whole chain end to end:

```
docker compose exec api python -m scripts.auth_smoke_test
```

### LLM layer

`app/llm.py` splits generation from embeddings into two separate
interfaces (§25.4), since they have unrelated cost/latency/determinism
profiles:

- `LLMClient` (classify, extract_attributes, generate_explanation) —
  `AnthropicLLMClient` is the concrete implementation. Construction fails
  loudly without `ANTHROPIC_API_KEY` (same pattern as the Clerk stub);
  every method is a deliberate `NotImplementedError` pointing at the
  sprint that wires it for real.
- `EmbeddingClient` (embed_document, embed_query) — `LocalEmbeddingClient`
  runs `BAAI/bge-small-en-v1.5` in-process via `sentence-transformers`,
  not a hosted API. Zero marginal cost, deterministic (pinned model, no
  provider-side version drift — matters for Sprint 5–6's "fixed inputs
  reproduce identical scores" exit criterion), and already runs inside the
  existing Celery worker. Unlike the Anthropic side, this one is real now,
  not stubbed. BGE models need different handling for queries vs.
  documents being indexed — see the module docstring before calling either
  method.

Regenerate the OpenAPI spec after any route change:

```
docker compose exec api python -m scripts.export_openapi
```

## Status

**Sprint 0 (Foundations) — complete.** Monorepo, docker-compose, DB schema
v0, Alembic migrations (0001–0004), RLS (including the login self-lookup
case), the auth scaffold (dev identity + Clerk stub + app session tokens),
the `LLMClient`/`EmbeddingClient` split, and `openapi.yaml` are all in
place — verified via smoke tests, not just declared done. Terraform (VPC,
RDS, Secrets Manager, S3) is the one item left unstarted; it only matters
once there's somewhere to deploy to, so it doesn't block Sprint 1–2.

**Sprint 1–2 (Onboarding & Catalog) — complete.**
`/organizations/me`, `/business-profiles/{org_id}`, and full `/products`
CRUD are wired and RLS-protected (migration 0006). CSV catalog upload
dispatches to a Celery task with row-level error handling ("Row 4: missing
description") — a bad row is rejected and recorded, the rest of the file
still processes. `extract_attributes()` now makes a real Anthropic call
(category + tags; the fuller §17 attribute set is Sprint 3-4+). The
Shopify connector is a feature-flagged stub
(`shopify_connector_enabled=False`) — blocked on a Shopify Partner account
+ Admin API access not yet obtained; see
`app/connectors/shopify.py`'s module docstring. Verified end-to-end via
`scripts/onboarding_catalog_smoke_test.py` and a real click-through in the
browser (`apps/web`) — Signup → Org Setup → Business Profile → Catalog
Upload → Catalog Management, all six screens live under `apps/web/app`.
Auth screens use a dev-login stand-in (`lib/session.ts`) until Clerk is
wired for real, same as the backend's own `/auth/dev-login`.

Two more real bugs surfaced only by that browser run, past what
`onboarding_catalog_smoke_test.py`'s single-upload-per-container-lifetime
run ever exercised — both fixed in `app/tasks/catalog.py`: the Celery
task's second-ever invocation in a worker process raised "Future attached
to a different loop" (it was reusing `app/db.py`'s module-level asyncpg
engine, which binds to whichever event loop first touches it, across
`asyncio.run()` calls that each spin up a fresh loop — fixed by giving
every task invocation its own engine, disposed at the end); and a nav-bar
component kept showing "Login/Signup" right after a successful sign-in,
since client-side navigation doesn't remount it and its session check only
ran once on mount — fixed by re-checking on every route change.

**Sprint 3–4 (Ingestion & Detection) — complete.** Pre-sprint gate
resolved: Google Trends (no official API — pytrends carries ToS risk) and
Reddit (plan explicitly gates it on a licensing check) are both
feature-flagged stubs (`app/connectors/google_trends.py`,
`app/connectors/reddit.py`), same "fail loudly, no fake data" pattern as
Shopify. The curated seed list (`app/ingestion/seed_list.py`) is the one
live source — split into two named feeds so ">=2 sources" is provable now
rather than deferred; documented as a deliberate scope reading, not a
shortcut taken quietly.

New: `raw_signals` and `trends` (migration 0007) are deliberately NOT
tenant-scoped/RLS — trends are detected once across the whole corpus and
matched to every org's catalog later (Sprint 5-6), so they're platform
data, not any one org's (see `app/models.py`'s module docstring).
`detect_trends` clusters via cosine similarity (two-phase: attach to an
existing trend first, then greedily cluster whatever's left) and promotes
a cluster to a Trend once it clears both `trend_min_sources` (2) and
`trend_min_signals` (5). `classify_trends` wires `LLMClient.classify()`
for real (trend_type + category, same taxonomy products use).
`dedup_trends` auto-merges at >=0.90 similarity + overlapping category
(BR-002), unioning evidence rather than discarding either trend's
signals; anything short of that lands in `trend_merge_queue` for Sprint
9's admin review screen, tagged with why (below the similarity bar,
category mismatch, or awaiting classification).

One real calibration finding worth flagging: the 0.80 clustering
threshold guessed at design time promoted **zero** trends the first time
this ran against real embeddings — genuinely different sentences sharing
a topic (not paraphrases) landed at 0.65-0.82 cosine similarity with
`bge-small-en-v1.5`, not the near-0.98 a paraphrase check earlier had
suggested. Recalibrated to 0.65 against the actual observed data (noise
topped out at 0.58) — see `trend_cluster_similarity_threshold`'s comment
in `app/config.py`. Verified end-to-end via
`scripts/ingestion_detection_smoke_test.py`: the real pipeline against
real seed data (exactly one trend promoted, source_count=2,
signal_count=6, unrelated signals correctly excluded), plus
`dedup_trends`' four branches against synthetically-constructed
exact-similarity inputs (auto-merge, below-threshold, category-mismatch,
awaiting-classification) — precise threshold behavior isn't reliably
testable through hand-picked natural language, so that half uses
constructed vectors instead. Also re-ran every earlier sprint's smoke
test as a regression check — all still pass.

**Sprint 3-4 retrofit (migration 0008) — complete.** Prompted by a direct
question ("are we adding all open-source ingestion points?") that led to
re-reading §11-14 side-by-side with what had shipped, rather than trusting
the sprint plan's bullet summary. §11 confirms the narrow-source design
was correct (explicit rule: never scrape a platform whose ToS forbids it;
everything beyond Google Trends/Reddit/the seed list is Phase 2, paid/
licensed) — but §12-14's actual pseudocode surfaced six real gaps against
what shipped, not just calibration choices:

- New trends now promote to `status='unvalidated'` (spec's exact word),
  not `'active'` — every status filter checks `!= "merged"` instead of
  `== "active"`, so a possible future `'validated'` state won't need
  another retrofit.
- `detect_trends` canonicalizes each promoted cluster's name
  (`LLMClient.canonicalize()`, new) and records every other phrasing as a
  `TrendAlias` (§13 steps 1-2) — "run clubs"/"running clubs" now become
  one canonical title with the variants preserved, not silently dropped.
- `raw_signals.engagement` is ingested and summed — never averaged — into
  `Trend.total_engagement` on every membership change, matching §13's
  explicit merge rule ("sums engagement metrics, not averages, to avoid
  diluting true velocity").
- `classify_trends` treats `trend_type` as multi-label (spec: "not
  exclusive of Gen Z but not limited to it"), not the single-label it
  shipped with; `CATEGORY_TAXONOMY` now matches §14's own 10-category
  assumption instead of a 6-category list improvised earlier.
- Self-reported classification confidence (`classification_confidence`)
  gates a `classification_needs_review` flag below 0.55 — §14's exact
  threshold. Anthropic's tool-use API has no token-level softmax the way a
  traditional classifier would; self-reported confidence is a documented
  pragmatic substitute, not the same measurement (see `LLMClient.classify()`).
- `dedup_trends` now keeps the **older** trend as canonical on merge
  (§13's literal words), not whichever side has more signals.

Also carried forward from Sprint 3-4's own build: the 0.80 clustering
threshold guessed at design time promoted **zero** trends the first time
it ran against real embeddings — genuinely different sentences sharing a
topic (not paraphrases) landed at 0.65-0.82 cosine similarity with
`bge-small-en-v1.5`, not the near-0.98 a paraphrase check had suggested.
Recalibrated to 0.65 against the actual observed data — see
`trend_cluster_similarity_threshold`'s comment in `app/config.py`.

Verified end-to-end via `scripts/ingestion_detection_smoke_test.py`
against a real embedding model and real seed data (exactly one trend
promoted, `total_engagement` correctly summed from real per-signal
values, every other phrasing recorded as a `TrendAlias`), plus
`dedup_trends`' four branches against synthetically-constructed
exact-similarity vectors, including an explicit "older trend survives a
merge" check with deliberately distinct `created_at` timestamps (two rows
inserted in the same transaction share Postgres's frozen
`now()`/`transaction_timestamp()`, so this needed forcing to be
meaningful rather than accidentally passing). Re-ran every earlier
sprint's smoke test as a regression check — all still pass.

**Sprint 5-6 (Client Graph & Strength/Relevance) — complete.** Built
against a direct read of §15-19 (not the sprint-plan summary), per the
retrofit lesson from Sprint 3-4. Where the source document named an input
with no data source and no infrastructure to compute it — trend audience
embeddings, trend geography/price-band, per-signal commercial intent —
the real infrastructure was built rather than proxied: new `LLMClient`
methods (`infer_audience_description()`, `score_novelty()`), two new
taxonomies (`PRICE_BAND_TAXONOMY`, `GEOGRAPHY_TAXONOMY`), and
`RawSignal.has_purchase_intent`, all lazily computed once and cached —
which is also what makes the exit criteria's "fixed inputs reproduce
identical scores" hold: a re-run touches zero LLM calls once everything's
cached, so it's pure deterministic arithmetic.

- `compute_lifecycle` (`app/tasks/lifecycle.py`) — EMERGING →
  ACCELERATING → PEAK → DECLINING → DORMANT from a real daily
  `trend_metrics` time series, not the cumulative `signal_count` (a
  monotonically-increasing total can never trigger "declining," so this
  had to be a genuine per-day snapshot). Two pseudocode gaps resolved and
  documented rather than guessed silently: "~0 within ±10%" read as
  relative to the trend's own rolling-max scale, and the one stage
  combination the four rules don't cover (positive but decelerating
  growth past the EMERGING window) retains the previous stage rather than
  inventing a fifth rule.
- `build_client_graph` (`app/tasks/client_graph.py`) — a versioned JSONB
  snapshot per org, event-driven on catalog/profile changes (wired into
  the product CRUD and business-profile endpoints), not just a scheduled
  job.
- `map_products_to_trends` (`app/tasks/mapping.py`) — §17's exact formula
  (`0.5·semantic_sim + 0.3·attribute_overlap + 0.2·category_match`),
  BR-005's ≥0.45 threshold; a pair that later drops below the bar gets its
  mapping row deleted, not stored-and-hidden.
- `score_trend_relevance` (`app/tasks/relevance.py`) — §18/§19's TrendStrength
  and ClientRelevance formulas, weights read live from the versioned
  `scoring_rules` table (BR-018: immutable once published) and every
  score tagged with the version that produced it.

Two real bugs found by actually running this, not by review: a "keep
declining since" calculation used the trend's own creation date as a
fallback when no prior lifecycle event existed, which classified a
30-day-old trend as DORMANT on its very first-ever DECLINING
classification instead of DECLINING (zero evidence it was ever declining
before that exact moment, no matter how old the trend is) — fixed to
only measure duration once the most recent recorded event is itself
DECLINING. And a smoke-test cleanup block that deleted RLS-protected rows
without calling `set_tenant()` first, silently deleting zero rows on
every one of them, which then surfaced as a foreign-key violation that
rolled back the entire cleanup transaction, undoing even the deletes that
had worked.

Verified end-to-end via `scripts/relevance_smoke_test.py`: a synthetic
trend with a hand-constructed declining `trend_metrics` history flips to
DECLINING within one `compute_lifecycle` run; editing a product over real
HTTP triggers an event-driven graph-version bump; a real product/trend
pair maps at 0.632 (above BR-005's 0.45) and is visible on both
`GET /trends/{id}` and `GET /products/{id}/trend-mappings`; and
`score_trend_relevance` run twice in a row reproduces bit-identical
`trend_strength`/`client_relevance`, tagged with the active
`scoring_rules` version. Re-ran every earlier sprint's smoke test as a
regression check — all still pass.

**Sprint 7 (Opportunity, Confidence & the BRE) — complete.** Built
against a direct read of §20-23, BR-004/006/007/018, and §24's fully
worked "MoveWell" client example — again per the retrofit lesson, not
the sprint-plan summary.

- `score_opportunities` (`app/tasks/opportunity.py`) — §20's exact
  formula (`base × timing_multiplier × (1+0.1·commercial_potential) ×
  (1-0.2·saturation_penalty)`), writing onto the same
  `trend_relevance_scores` row Sprint 5-6 created (completing one
  scoring cycle, not starting a new one). `saturation_penalty` — named
  as `[ASSUMPTION] proxy: source density of "brand launch" language" —
  got the same real-infrastructure treatment as Sprint 5-6's gaps: a new
  per-signal LLM classification (`RawSignal.mentions_brand_launch`),
  not a placeholder constant.
- §21's Confidence formula — `classification_confidence` and
  `source_confirmation` reuse existing columns directly;
  `historical_accuracy` defaults to the spec's own literal cold-start
  value (0.5) since there's no `outcomes` table yet — that one genuinely
  is out of scope, not a shortcut standing in for missing
  infrastructure the way Sprint 5-6's gaps were.
- `generate_recommendations` (§22) — the decision table applied exactly
  as pseudocode order (BR-004's confidence gate first), and
  `LLMClient.generate_explanation()` wired for real: it returns an
  `ExplanationText` (why_matched/risks/suggested_next_step), not a bare
  string — only a third of §22's mandatory explanation object is
  actually LLM-authored prose, the rest (evidence_links,
  affected_products, lifecycle, confidence) is structured data the code
  already has and assembles around it.
- BR-018 proven, not just implemented: `scoring_rules` v1 (Sprint 5-6)
  is now inactive and **v2** (migration 0011) is active, carrying v1's
  weights forward unchanged plus the new Opportunity/Confidence weights
  and §22's decision thresholds — an in-place edit was available and
  deliberately not taken.
- Closed a real Sprint 3-4 gap found while reading §24's worked example:
  trends now transition `unvalidated → validated` in `dedup_trends` once
  they clear a dedup pass without being merged away (the status only
  ever had two real values before this).

Verified via `scripts/opportunity_smoke_test.py` two ways: the decision
function checked directly against §24's own worked numbers, including
the one case the source document itself flags as a **correction** — a
naive "PEAK lifecycle always → MARKET" reading is wrong once Opportunity
drops below 55 (Pilates: Opportunity=38.2 → MONITOR, not MARKET) — and
the full pipeline end-to-end (BR-004's confidence gate, BR-006's
mapping-gated opportunity creation, and the mandatory explanation
carrying evidence links, affected products, lifecycle, confidence, and
at least one risk statement). Re-ran every earlier sprint's smoke test
as a regression check, including confirming v2's carried-over weights
reproduce Sprint 5-6's exact scores — all still pass.

**Sprint 8 (Client Dashboard Surface) — complete.** Built against a direct
read of §26 (the full 23-screen inventory) and §27.7-27.13's wireframes,
not the sprint-plan summary. First frontend-heavy sprint since Sprint 1-2.

Backend additions:

- `alert_rules`/`alert_history` (migration 0012) — named apart from
  §30.2's literal "alerts" table since rules and history are genuinely
  different resources with different lifecycles (see `app/models.py`'s
  module docstring). `Opportunity.status` gained `'acted'`/`'dismissed'`
  alongside the Sprint 7 default `'active'`, set via the new
  `POST /opportunities/{id}/act|dismiss` (§27.10/27.11's action buttons).
- `evaluate_alerts` (`app/tasks/alerts.py`) — BR-008 checked as two
  explicit halves, not one combined condition: a threshold crossing AND
  the opportunity not already dismissed. Idempotent per (rule,
  opportunity) pair via `alert_history`'s own `UNIQUE` constraint (not
  just an in-memory check a retry could race past); webhook delivery is a
  real `httpx` POST, email is honestly recorded `'failed'` with "not yet
  wired" (no SMTP integration exists — same category of gap as
  Shopify/Google Trends, not faked as sent).
- Three new read endpoints the dashboard screens needed and didn't have:
  `GET /trends/relevant` (§27.9 — trend-shaped, not opportunity-shaped,
  so a card can link straight to Trend Detail), `GET /trends` gained
  Type/Category/Lifecycle/Search filters plus a `relevant` flag and this
  org's own `trend_strength` (§27.8's "Relevant?" and "Strength"
  columns — TrendStrength is per-org, not platform-wide, even on this
  platform-wide-trend screen), and `GET /products/{id}/trends` (§27.12,
  carrying `opportunity`/`action` alongside `match_score`, unlike the
  existing `/trend-mappings` which only has the latter).
- New alerts CRUD router (`GET/POST /alerts`, `PUT/DELETE /alerts/{id}`,
  `GET /alerts/history`) — distinct from `app/tasks/alerts.py`, same
  resource, different layer, no import collision.
- `ProductResponse` gained `attributes` (§27.12's "Attributes:
  use_case[hydration,fitness], material[steel]" was never exposed over
  HTTP before — only `category`/`tags` were).

Frontend: Dashboard (`/`), All Trends Explorer (`/trends`), Relevant
Trends (`/trends/relevant`), Trend Detail (`/trends/[id]`, extended with
Scores/Recommended Action beyond Sprint 3-4's read-only version),
Opportunity Detail (`/opportunities/[id]`), Product Detail
(`/products/[id]`, new — linked from Catalog Management's new "View"
button), and Alerts (`/alerts`) — all under `apps/web/app`, using the
Sprint 1-2 session/styles conventions. Each has the wireframe's own empty
state (`"No opportunities yet — check back after your first detection
cycle"`, `"No relevant trends match your filters"`,
`"No alert rules yet"`, etc.) and Trend Detail keeps an explicit
`"Evidence failed to load" [Retry]` error state per §27.10.

One documented simplification: §27.11's bar chart is literally
"Strength/Relevance/Timing", but §20's `timing_multiplier` is a
transient factor inside `score_opportunities` — baked into the final
Opportunity number, never persisted as its own column. Shown instead:
Strength/Relevance/Opportunity as real bars, with lifecycle stage
labeled alongside as the qualitative stand-in for "timing" — documented
in `OpportunityDetailPage`'s own module comment rather than silently
swapped.

Verified two ways: `scripts/alerts_smoke_test.py` exercises BR-008 as
three separate cases (a fresh rule fires once and is idempotent on
re-evaluation; a second, brand-new rule against the same still-active
opportunity also fires — proving idempotency is per-(rule, opportunity),
not a blanket per-opportunity suppression; a third, never-fired rule does
NOT fire once the opportunity is dismissed), plus the three new read
endpoints and alert rule CRUD; and a real click-through in the browser
(`apps/web`) — Signup → Dashboard → All Trends → Trend Detail → Relevant
Trends → Catalog → Product Detail → Alerts (create/deactivate/delete a
rule) — with zero console errors at every step. Re-ran every earlier
sprint's smoke test as a regression check — all still pass, except
`ingestion_detection_smoke_test.py`'s status assertion, which fails on a
re-run for a pre-existing, documented-in-the-script reason unrelated to
this sprint (it deliberately never deletes its own platform-wide trend
output, so a re-run finds a trend an earlier run's own `dedup_trends`
pass already validated).

**Sprint 9 (Reports & Admin App) — complete.** Built against a direct read
of §26's Admin Application screen inventory, §27.18-27.23's wireframes,
§32's job table, §34's Roles and Permissions matrix, and §40's
"Data Isolation"/"Admin Rules" acceptance criteria — not the sprint-plan
summary.

The first real architectural decision this sprint: platform-scope users
(`super_admin`/`platform_admin`, seeded roles since migration 0001, never
used until now) still need an `organization_id` — every `users` row does,
and rewriting that would touch the JWT shape, every RLS policy, and
`get_current_user()` itself. Instead they belong to one reserved pseudo-org
(`organizations.status = 'platform'`, seeded migration 0013) that no real
client ever touches — zero schema/auth-flow changes elsewhere. That still
leaves genuinely cross-tenant reads unreachable under ordinary `app_user`
RLS (no single request's `app.current_org` can ever be "every org" at
once) for the one screen that needs them — Admin Client Management's
per-org product counts. Migration 0013 extends Sprint 0's "two roles, on
purpose" to three: `app_admin` (NOSUPERUSER, BYPASSRLS, SELECT-only,
narrowly granted per table as each admin feature actually needed it —
migration 0014 widened it again for the scoring-rules simulator) — used
only by `get_admin_db()`, only from routes already gated by
`require_role("super_admin", "platform_admin")`. Every other admin
router reads tables that were never RLS'd in the first place
(`trends`, `trend_merge_queue`, `scoring_rules`, the new `trend_sources`/
`job_runs`) and needs no bypass at all.

- `require_role()` (`app/auth/dependencies.py`) gates all six new
  `/admin/*` routers — deliberately not a retrofit of §34's finer
  client_admin/manager/viewer distinctions onto every Sprint 1-8
  endpoint; the sprint plan itself defers that "full sweep of every §40
  acceptance-criteria row" to Sprint 10.
- Admin Trend Management (`admin_trends.py`) is mostly free: the Sprint
  3-4 retrofit already built `trend_merge_queue` "surfaced to Sprint 9's
  admin review queue; this sprint only populates it" — `[Merge]` reuses
  `_merge_trends()` verbatim (the exact function `dedup_trends` uses for
  an auto-merge), so a human-approved merge and an automatic one behave
  identically, not two parallel implementations.
- Admin Rules/Scoring Management (`admin_scoring_rules.py`) — draft ->
  simulate -> publish -> rollback. `[Simulate]` is real, not decorative:
  it re-runs the actual `_compute_trend_strength`/`_compute_client_relevance`
  formulas against a sample of already-scored (trend, org) pairs under the
  draft's weights, read-only (nothing written — every input those
  formulas read is already cached, the same property that makes
  score_trend_relevance's own re-runs deterministic). `[Rollback to vX]`
  and `[Publish]` are the same backend action (flip which row is
  `active`) — the frontend picks the honest label based on whether the
  target was ever published before. The §40 "Admin Rules" acceptance
  criterion — "prior opportunities retain their original version
  reference (no retroactive score mutation)" — holds structurally, not by
  a check added here: publish/rollback never touch an existing
  `trend_relevance_scores` row's `scoring_rules_version` string, only the
  `active` flag on `scoring_rules` rows.
- Admin Data Source Management (`admin_sources.py`) — new `trend_sources`
  table, seeded with the two real seed-list feeds plus google_trends/
  reddit. `[Disable]`/`[Retry]` genuinely gate `app/ingestion/seed_list.py`
  now (a disabled source's items are skipped, not just hidden in the UI)
  — but only for those two: google_trends/reddit stay gated by their own
  `settings.*_connector_enabled` flags regardless of this column, since
  that gate is a real ToS/licensing question, not administrator
  preference, and a UI switch deliberately can't override it (`legal_basis`
  explains why, shown directly in the admin screen). `source_health_check`
  (`app/tasks/sources.py`) reports honestly — `UP` for the two real,
  deterministic feeds, `STUB` for the two env-flag-gated ones, never a
  fabricated uptime number.
- Admin Monitoring (`admin_monitoring.py`) — new `job_runs` table,
  written by `app/jobs.py::track_job()`, wrapped around the top-level
  orchestration function for every named job in §32's table (not every
  helper, and not the per-org event-driven variants that fire far more
  often than the wireframe's "detect_trends · 10m ago · OK · 4m" rows are
  meant to reflect). `[Retry]` re-dispatches the real Celery task.
- Reports (`reports.py` + `app/tasks/reports.py`'s
  `send_scheduled_reports`) — `format` is honestly `'html'`, not `'pdf'`:
  no PDF-rendering library is wired, so the job table's own "PDF/HTML
  report" is read as "HTML this sprint," not faked. Email delivery is the
  same honest-stub pattern as Sprint 8's alerts (genuinely rendered and
  stored either way; only "sent" is unwired).
- `/auth/dev-admin-signup` — local-only bootstrap for a platform-scope
  identity, mirroring `/auth/dev-login` + `/auth/signup`'s pattern; a
  second call for the same identity logs in via the existing
  `/auth/login` unchanged, since nothing about that endpoint assumes a
  client role.

One real bug found by the browser click-through that no smoke test would
have caught (server-side logic was correct; the UI's decision of *which*
button to show was wrong): the weight editor's `[Rollback to vX]` button
was gated on "some other published version exists," then rolled back to
whichever version was currently *selected* — for a brand-new, never-
published draft, that meant offering a "Rollback" button that would only
ever hit the backend's own (correct) 400 rejection. Fixed to gate
Publish-vs-Rollback purely on whether the *selected* version itself has
ever been published, removing the need for that separate list entirely.
A second, smaller one: re-enabling a disabled seed-list source didn't
reset its `status` badge off `'DISABLED'` until the next
`source_health_check` tick — fixed to report `'UP'` immediately, since
both toggleable sources are real and deterministic, not something that
needs a health check to confirm.

Frontend: Admin Dashboard, Admin Client Management, Admin Trend
Management, Admin Data Source Management, Admin Rules/Scoring Management
(the weight editor renders nested lookup-table weights like
`opportunity.timing_multiplier` — keyed by lifecycle stage, not a flat
number like every other weight — as their own sub-grid rather than
assuming every group is one level deep), Admin Monitoring — all under
`apps/web/app/admin`, gated client-side by the same role check the
backend enforces, plus `/admin/login` (local-only bootstrap) and a
distinct `AdminNav`/admin-mode `NavBar`, matching §27's "separate Admin
sidebar" description. Client-facing Reports screen at `/reports`.

Verified via `scripts/admin_smoke_test.py` (every admin router, plus an
explicit BR-018 check: capture a `trend_relevance_scores` row's version
string, publish a brand-new version, re-read the same row, assert it's
untouched) and a real browser click-through of every admin screen plus
Reports (create/edit/pause a schedule, generate and view a real rendered
digest, toggle a source, the full draft/simulate/publish/rollback cycle)
— both bugs above were caught and fixed during that click-through, not
guessed at. Full regression suite re-run clean.

See `../sprint-plan.md` for the full sprint-by-sprint plan and exit criteria.
