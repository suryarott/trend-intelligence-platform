# Trend Intelligence Platform

B2B decision layer for trend-sensitive product brands — catalog-aware trend
relevance, explainable recommendations (ACT NOW / TEST / MARKET / MONITOR /
IGNORE).

Architecture, stack, and deployment plan: see the published "Building the
Decision Layer" doc (linked in project notes). Full product spec: see
`Market_Trend_Intelligence_Product_Development_Document.pdf` one level up
from this repo.

**Current status of every feature:** [docs/FEATURE_REGISTER.md](docs/FEATURE_REGISTER.md).
The sprint notes below are history; where they disagree with the register,
the register is current.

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

- `LLMClient` (classify, extract_attributes, generate_explanation, and 3
  more) — pluggable via `LLM_PROVIDER`. `GeminiLLMClient` (default, and
  what production runs; `OpenRouterLLMClient` answers if it hard-fails)
  fails loudly without `GEMINI_API_KEY`, same pattern as the Clerk
  stub. (The Anthropic client was removed 2026-10-08: no key was ever set
  on production.) `OllamaLLMClient` (`LLM_PROVIDER=ollama`) is the free, self-hosted
  alternative: a small open-weight model (`granite4.1:3b` by default) run
  entirely inside the `ollama` docker-compose service, no API key or
  external network call — see `infra/docker-compose.yml`'s `ollama`
  service comment for the one-time model pull, and `app/config.py`'s
  `llm_provider` docstring for why this replaced a previous Groq-based
  provider (a hosted third party's own network block, unrelated to this
  codebase). Every trend/product `category` classification also has a
  fully local, non-LLM fallback (`app/category_classifier.py`, embedding
  cosine-similarity) for when neither provider is reachable — see that
  module's docstring for what it can and can't cover.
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
still processes. `extract_attributes()` now makes a real model call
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
resolved: Google Trends (at the time no official API — pytrends carries
ToS risk; Google has since opened a limited-access alpha, see
docs/DATA_ACQUISITION_TIERS.md) and
Reddit (plan explicitly gates it on a licensing check) are both
feature-flagged stubs (`app/connectors/google_trends.py`,
`app/connectors/reddit.py`), same "fail loudly, no fake data" pattern as
Shopify. The curated seed list (`app/ingestion/seed_list.py`, removed 2026-12-25) was the one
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

**Sprint 10 (Hardening & Pilot Prep) — complete.** Built against a direct
read of §37 (Non-Functional Requirements), the full §40 acceptance-criteria
table, and §39/§41 (Development Plan / Final Product Blueprint's pilot
strategy) — not the sprint-plan summary.

- **RLS audit** (`scripts/rls_audit.py`) — not a hand-maintained checklist:
  it introspects `pg_class`/`pg_policy` directly and classifies every table
  SQLAlchemy knows about as tenant-scoped (has `organization_id`) or
  platform-wide, so a future table that should have RLS but doesn't would
  fail the audit automatically rather than needing someone to remember to
  update a list. It found a real classification gap on its very first run
  after `audit_logs` landed later this same sprint (see Audit logging
  below) — a table with `organization_id` the script assumed needed RLS,
  when that column is nullable there specifically because not every
  admin action is org-scoped; fixed with an explicit, documented
  exception rather than silently loosening the check. Clean pass across
  all 25 tables (13 tenant, 12 platform-wide) spanning every sprint since
  Sprint 0.
- **Cross-tenant test suite** (`scripts/cross_tenant_isolation_smoke_test.py`)
  widened from Sprint 9's products/opportunities coverage to every other
  tenant-scoped router: business profiles (a route-path-based 403 check,
  a genuinely different enforcement mechanism than the row-id + RLS
  pattern everything else uses — worth proving on its own), alert rules,
  and reports/scheduled reports.
- **§34 client role matrix retrofit** — Sprint 9 deliberately deferred
  this ("a much larger, orthogonal change"); Sprint 10 does it.
  `require_role()` (already built for the admin routes) now also gates
  the client-scope distinctions from §34's matrix:
  `CLIENT_ADMIN_ONLY` on org settings, `CLIENT_EDITOR_ROLES`
  (client_admin + client_manager) on business profile edits, catalog
  CRUD, opportunity act/dismiss, and alerts/reports configuration —
  viewer stays read-only everywhere, matching §34's ✅/✅/❌ pattern
  exactly. No Team Management screen exists to invite a client_manager
  or viewer through the app yet (§26 screen 17 was never built), so
  `scripts/client_role_matrix_smoke_test.py` creates them directly via
  the DB — the exact row shape a future invite flow would insert — then
  logs each in for real through `/auth/login` and drives every gated
  endpoint over real HTTP. Two §34 rows still have no endpoint to gate at
  all: "Invite/remove team members" and "Submit feedback/outcomes" (the
  `feedback` table was never built — see the Feedback Loop note below).
- **Audit logging** (§37 NFR: "All write operations to client data and
  all admin actions logged immutably") — new `audit_logs` table
  (migration `0015_audit_logs`, matching §30.2's schema exactly),
  written via `app/audit.py::write_audit_log()` from every admin
  router's mutating endpoint, read back via the new
  `GET /admin/audit-logs` (a new section on the Admin Monitoring
  screen). "Immutably" is enforced with an explicit `REVOKE UPDATE,
  DELETE ... FROM app_user` — a real bug caught while building this, not
  a documentation-only claim: migration 0001's own
  `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ... UPDATE, DELETE ...
  TO app_user` silently hands every *new* table those grants the moment
  it's created, so the narrower `GRANT SELECT, INSERT` migration 0015
  first tried did nothing to take them back away — caught by literally
  attempting an `UPDATE` as `app_user` against the live table and
  watching it succeed, not by reading the GRANT line and assuming it was
  sufficient. Fixed, and now a permanent regression check in
  `scripts/admin_smoke_test.py` (attempts both, asserts
  `InsufficientPrivilegeError`).
- **NFR load test** (`scripts/nfr_load_test.py`) — a real load test
  against real data at real scale, not a projection from a smaller
  sample: 5,000 platform-wide `Trend` rows and 500 `Organization` rows
  actually inserted (seeded via the admin/superuser DSN directly — a
  bulk insert spanning 500 different tenants' rows has no single org to
  `SET LOCAL app.current_org` to, and looping 500 individual RLS-scoped
  inserts just to seed load-test data would defeat the point of a load
  test), each org given a real product mapped to ~25 trends (a
  plausible relevant-subset size — no real client's catalog matches
  every tracked trend either), then the actual `score_trend_relevance`/
  `score_opportunities` pipeline run across the whole thing, timed
  end-to-end, plus real HTTP p95 latency measurements against the live
  API. Results:

  - **Scoring batch** (`score_trend_relevance` + `score_opportunities`,
    500 orgs × 5,000 trends, 12,500 mappings, 12,500 opportunities
    actually written): **794.3s total — PASS**, ~9× under the 2h/7200s
    budget with real margin to spare, not a near-miss. `score_trend_relevance`
    averaged 491.7ms/org, `score_opportunities` 1096.9ms/org (the
    heavier of the two — confidence scoring, saturation-penalty
    classification, and recommendation/explanation generation all run
    per opportunity).
  - **`GET /opportunities`** (org-scoped, the size a real dashboard load
    actually is): **p95=31ms — PASS**, comfortably under the 500ms budget.
  - **`GET /trends`** (the full 5,000-row platform-wide corpus, unpaginated):
    **p95=1776ms — OVER BUDGET.** A real, honest finding, not smoothed
    over: `list_trends()` (`app/routers/trends.py`) has no `?page=`/
    `page_size` support — every sprint that touched this endpoint added
    filters, never pagination. At 5,000 rows it's serializing the whole
    corpus every call. [NOT YET IMPLEMENTED]: pagination on
    `GET /trends` — tracked in `docs/PILOT_RUNBOOK.md`'s Known Gaps, real
    scope for the next sprint that touches this screen, not a
    correctness bug (the data returned is still right, just slow at this
    scale). `GET /trends/relevant` and `GET /opportunities` — the
    screens a client actually lands on day to day — are both org-scoped
    and stayed fast throughout.

- **§40 full sweep** and **§37 NFR compliance** — see the tables below.
  Every module either has a passing automated check or an explicit,
  reasoned waiver; nothing is silently unaddressed.
- **Pilot onboarding runbook** — `docs/PILOT_RUNBOOK.md`. Pre-onboarding
  checklist, the step-by-step for bringing on one design-partner brand
  with what's actually built (including the Team Management gap's
  workaround), a symptom → where-to-look troubleshooting table, §41's
  pilot success metrics mapped to what's measurable today vs. not yet
  built, and the bug-bash regression sweep to run before each new brand.
  Doubles as this sprint's "bug bash" output: a `[NOT YET IMPLEMENTED]`/
  `[ASSUMPTION]`/`[SCOPE NOTE]`/`[NEEDS VALIDATION]` grep sweep across
  the whole codebase, compiled into one Known Gaps list rather than left
  scattered across docstrings.

### §37 NFR compliance

| NFR | Status | Detail |
|---|---|---|
| API p95 latency < 500ms (read endpoints) | ⚠️ Partially met | `GET /opportunities` (org-scoped, what a client actually loads): p95=31ms, well within budget. `GET /trends` (the full unpaginated 5,000-row platform-wide corpus): p95=1776ms, over budget — a real, named gap (missing pagination), not glossed over. See load test results above. |
| Scoring batch, 500 orgs × 5,000 trends, within 2h | ✅ Met, real margin | 794.3s actual vs. 7200s budget (~9× under). See load test results above. |
| Scalability (stateless API, per-org parallel scoring) | ✅ Met | FastAPI is already stateless (no in-process session state — the JWT carries everything); scoring is already per-org isolated (`_score_all_orgs()` loops per org, one org's failure doesn't block another — §12's job table). True horizontal *parallelism* (multiple worker processes) is a deployment-config choice (Celery concurrency/replica count), not a code change. |
| Multi-tenancy — RLS on every tenant table, no cross-tenant leakage | ✅ Met | `scripts/rls_audit.py` + `scripts/cross_tenant_isolation_smoke_test.py`, both passing. |
| Audit logging | ✅ Met | See above. |
| TLS everywhere, secrets in managed vault, dependency scanning, pen testing | **Waived** | No deployment target has ever existed for this codebase (Sprint 0's own README note carried forward) — there is nothing to put TLS in front of or a vault behind yet. Revisit before the pilot's real deployment, not before. |
| Availability — 99.5% uptime target | **Waived** | Same reason — an uptime target needs something actually running in production to measure against. |
| Data retention (raw signals 12mo then archived) | **Waived** | No retention/archival job has been built; the pilot's data volume and duration don't yet make this the highest-value next thing to build. Flagged, not forgotten. |
| Rate limiting (per-org, per-source) | **Waived** | No production traffic exists yet to protect against; a real, Redis-backed limiter (Redis is already provisioned) is a contained, well-scoped follow-up once there's traffic worth limiting. |
| Caching (Redis, dashboard/read-heavy endpoints) | **Waived** | Same reasoning — premature against a pilot-scale user count; the read-latency numbers above are what would actually justify it. |
| Disaster recovery (daily backups, PITR) | **Waived** | Needs a real managed Postgres instance to configure against; local `docker compose`'s `pgdata` volume has no backup story today. |

### §40 acceptance criteria — full sweep

| Module | Proven by |
|---|---|
| Onboarding | `scripts/onboarding_catalog_smoke_test.py` |
| Trend Detection | `scripts/ingestion_detection_smoke_test.py` |
| Deduplication | `scripts/ingestion_detection_smoke_test.py` (Part 2) |
| Lifecycle | `scripts/relevance_smoke_test.py` (DECLINING transition) |
| Product Mapping | `scripts/relevance_smoke_test.py` |
| Scoring | `scripts/relevance_smoke_test.py` (reproducibility) + `scripts/opportunity_smoke_test.py` |
| Recommendation | `scripts/opportunity_smoke_test.py` (BR-004 confidence gate) |
| Explainability | `scripts/opportunity_smoke_test.py` (§22 mandatory shape) |
| Alerts | `scripts/alerts_smoke_test.py` (BR-008, three cases) |
| Data Isolation | `scripts/rls_audit.py` + `scripts/cross_tenant_isolation_smoke_test.py` |
| Admin Rules | `scripts/admin_smoke_test.py` (explicit BR-018 mutation check) |
| Feedback Loop | **Not built** — no `feedback`/`outcomes` tables or endpoints exist (out of scope since Sprint 9's own text; carried forward, not silently dropped — see `docs/PILOT_RUNBOOK.md`'s Known Gaps). `historical_accuracy` stays the spec's own literal cold-start default (0.5) with no path to recalibrate it yet. |

Every row but one has a passing automated proof; the one that doesn't
(Feedback Loop) is a named, reasoned scope decision carried across three
sprints now, not an oversight.

**Post-Sprint-10: unstubbing ingestion — complete.** Not a numbered sprint
(the plan ends at 10) — a direct follow-up once real data became the
priority. Google Trends and Reddit go from "fails loudly, no client
wired" to real, working connectors; Celery Beat goes from "doesn't exist"
to actually scheduling every job in this codebase.

- **The scheduler** (§32's biggest outstanding gap, named explicitly in
  Sprint 10's own writeup): `infra/docker-compose.yml` gains a `beat`
  service, and `app/worker.py` gains a full `beat_schedule` — every job
  from `run_ingestion_pipeline` (30 min) through `source_health_check`
  (10 min, per spec) now actually fires on its own. The 2h-cadence chain
  (map → relevance → opportunity → alerts) is staggered 15 minutes apart
  within each even hour, a real if imperfect attempt at giving each stage
  a head start over the next, since Beat gives no ordering guarantee
  between separate entries.
- **Google Trends** (`app/connectors/google_trends.py`) — real, via
  `pytrends`. Verified live against the actual `trends.google.com`
  backend while building this, not assumed from docs: the "what's
  trending right now" endpoints (`trending_searches`/`today_searches`)
  currently 404 — a known, long-standing breakage in this unofficial
  library as Google's changed that page's format — so this isn't
  open-ended trend discovery. What does work, confirmed live:
  `interest_over_time()` (real relative search-interest, 0-100, for a
  keyword) and `related_queries()`'s "rising" list (real emerging terms
  Google associates with that keyword). So this is seeded-keyword
  tracking against `SEED_KEYWORDS` (one or two per §14 category, a
  starting watchlist to tune) — every number in it is real live data,
  just narrower than "discover anything trending anywhere." No account
  needed; still off by default (`GOOGLE_TRENDS_CONNECTOR_ENABLED=false`)
  since turning it on is a real ToS-exposure decision, not something
  this code should default to.
- **Reddit** (`app/connectors/reddit.py`) — real OAuth2
  (`client_credentials` grant, app-only, read-only — exactly what a free
  "script" app at reddit.com/prefs/apps gives you), pulling each
  `SEED_SUBREDDITS` entry's "hot" listing. Built against Reddit's own
  published API docs; **not live-tested** — no credentials exist in this
  environment, so the first real run against real credentials is the
  actual verification, same as any integration built against docs rather
  than a sandbox. Off by default for the same reason as Google
  Trends, plus Reddit's 2023 API-terms/pricing change specifically
  worth reviewing before this runs inside a paid product.
- **Shared ingestion mechanics** (`app/ingestion/common.py`) — the
  spam/language-filter/idempotent-insert/embed logic that used to live
  only inside `seed_list.py` is now one shared function all three
  sources call, so a signal gets identical treatment regardless of where
  it came from; `seed_list.py` itself is unchanged in behavior, only
  refactored to call the shared helper.
- **Per-source status now reflects real runs, not a permanent stub
  label** — `app/ingestion/google_trends.py`/`reddit.py` write
  `trend_sources.status`/`consecutive_failures`/`last_success_at`
  directly after every real run (auto-disabling past
  `trend_source_max_consecutive_failures`, same threshold
  `source_health_check` already used for the seed list). That periodic
  10-minute sweep (`app/tasks/sources.py`) deliberately stops touching
  those fields for these two once their env flag is on — calling either
  real API purely to "ping" it every 10 minutes would itself risk
  contributing to the rate-limiting this connector already has to pace
  around.
- **Admin Data Source Management** — the `[Disable]`/`[Retry]` toggle
  restriction from Sprint 9 (`_TOGGLEABLE`, only the two seed-list feeds)
  is gone; all four sources are toggleable now, since `trend_sources.enabled`
  is a real, meaningful switch for all of them. The env-level ToS/credential
  gate still can't be overridden from the UI — toggling a source on while
  its env flag is off honestly reports `status='STUB'`, not a fabricated `'UP'`.
- Verified via `scripts/google_trends_ingestion_smoke_test.py` — a real
  test against the live Google Trends backend (no credentials needed),
  run with the flag on: 32 real signals reached `raw_signals` (rising
  queries and interest-over-time readings for real keywords like
  "recovery sandals" and "running shoes") and `trend_sources` recorded
  `status='UP'`. Reddit has no equivalent live test yet — nothing to run
  it against in this environment.
- **Two real bugs the live run caught, both fixed, neither hypothetical**:
  `pytrends==4.9.2` calls `urllib3.util.retry.Retry(method_whitelist=...)`,
  a kwarg `urllib3` renamed to `allowed_methods` and removed outright in
  2.0 — every request failed with a `TypeError` before making an HTTP
  call, not a network/rate-limit issue as the connector's own error
  handling assumed. Fixed by pinning `urllib3<2.0` (`requests`, this
  repo's only other consumer, works fine on the 1.26.x line). Separately,
  `sentence-transformers`' unconstrained `torch>=1.11.0` was resolving to
  PyPI's default CUDA build — a 526MB wheel plus ~2GB of `nvidia-*`
  packages this CPU-only backend never uses, which turned one
  `requirements.txt` edit into a multi-hour rebuild. Fixed in
  `apps/api/Dockerfile` by installing `torch` from PyTorch's own CPU
  wheel index *before* the main `pip install -r requirements.txt`, so the
  later install sees `torch>=1.11.0` already satisfied and never touches
  the GPU wheel; combined with switching from `--no-cache-dir` to a
  BuildKit pip cache mount, a clean rebuild now takes minutes, not hours.
- Full regression pass after the refactor: 11 of the 12 smoke-test
  scripts pass clean. `admin_smoke_test.py` needed its own assertions
  updated (it expected `google_trends`/`reddit` to be non-toggleable —
  correct before this pass, stale now that all four sources are real).
  `opportunity_smoke_test.py` had a pre-existing cleanup-ordering gap
  (added in Sprint 5-6: its teardown didn't delete `client_graph_versions`
  before the org row, tripping a FK violation) — unrelated to ingestion,
  fixed while here. `ingestion_detection_smoke_test.py` fails on this
  shared dev database specifically because the live Google Trends run
  above added real "recovery sandals" signals onto a trend a *previous*
  `admin_smoke_test` run had already validated — confirmed by inspecting
  the row directly (`status='validated'`, `source_count=3`), not a defect
  in `common.py` or the detection pipeline; a fresh database would not
  reproduce it.

**What turning either source on actually takes** (the operator's own
action, not something this codebase can do on your behalf):

- *Google Trends*: set `GOOGLE_TRENDS_CONNECTOR_ENABLED=true`. That's it —
  no account, no key. Accepting pytrends' ToS exposure at whatever volume
  you run it at is the actual decision being made.
- *Reddit*: create a free "script" app at reddit.com/prefs/apps, set
  `REDDIT_CONNECTOR_ENABLED=true`, `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET`
  (and ideally `REDDIT_USER_AGENT` naming your own app — Reddit rate-limits
  by User-Agent). Worth a quick read of Reddit's current Data API Terms
  first, given the 2023 pricing/commercial-use changes.

  *(Both env flags above now live in `apps/ingestion-engine/.env`, not this
  app's — see the next section.)*

**Ingestion-engine split (2026-09): a separate service, not just new
sources.** Google Trends, Reddit, and a new Playwright/httpx web scraper
all moved out of this app into `apps/ingestion-engine/` — its own image,
its own Celery worker+beat, its own Redis database index (`.../1`, vs.
this app's `.../0` — full broker isolation, no queue-name juggling). This
app no longer holds Reddit credentials or any connector code at all; it
only reads what that service stages.

- **Why a separate service**: Playwright needs a real headless-browser
  runtime — Chromium plus hundreds of MB of OS-level shared libraries.
  Bundling that into `api`/`worker`'s image would have repeated the exact
  problem this project already hit once building the CPU-torch fix above
  — one dependency ballooning a shared image for everyone. The new
  service's `Dockerfile` starts from `mcr.microsoft.com/playwright/python`
  (browsers already baked in, pinned to match) instead.
- **The hand-off**: two new platform-wide tables, `staged_raw_signals` and
  `staged_products` (migration `0017_ingestion_engine`), written through a
  new `app_ingestion` role that can `INSERT`/`SELECT` on exactly those two
  tables and nothing else in the schema — the engine never touches
  `trend_sources`, never talks to this app over HTTP, never sees anything
  tenant-scoped. `app/tasks/staged_ingestion.py` reads and stamps
  `processed_at` on unprocessed rows every 30 minutes (same cadence as
  the rest of ingestion), then runs them through the exact same
  `app/ingestion/common.py::ingest_raw_signals()` every other source
  already used — a scraped signal gets identical spam/language/dedup/embed
  treatment to a Reddit post's.
- **[Disable] changed meaning for these three sources**: this app has no
  channel left to reach the engine, so it can't gate *fetching* anymore —
  toggling `enabled=false` for `google_trends`/`reddit`/`web_scraping` in
  `/admin/sources` now gates *consumption*. The engine keeps producing
  regardless; a disabled source's staged rows just sit there, paused, and
  flow through once re-enabled — not discarded.
- **Web scraping, concretely**: two-tier fetch (plain `httpx` first,
  Playwright only for a target marked `needs_js`), then either structured
  product extraction (`app/scraping/products.py` — JSON-LD for real
  e-commerce sites that publish it, or a small named parser for a
  specific site's own markup) or, for anything that isn't a product
  listing, `trafilatura`-based article-text cleaning. Ships pointed at
  two `books.toscrape.com` category pages by default — a real site built
  specifically for scraping practice (no `robots.txt`, "We love being
  scraped!" on every page) — **not** a production target; every other URL
  is the operator's own robots.txt/ToS call to add via
  `SCRAPE_TARGETS_JSON`, the same "off by default, a deliberate decision"
  pattern as the two flags above.
- **Verified live, for real, not assumed**: running the scraper against
  those two real `books.toscrape.com` pages pulled 31 real books (titles,
  prices, cover images, category) into `staged_products` and 31
  corresponding `staged_raw_signals` rows; the main app's pickup task then
  ingested all 31 into `raw_signals` and flipped `web_scraping`'s
  `trend_sources.status` to `'UP'` for real. One real bug this caught:
  the first version of `insert_products()` didn't attach `source`/
  `external_id` to a scraped product before writing it — a genuine
  `NOT NULL` violation the first time this actually ran, not a
  hypothetical; fixed in `apps/ingestion-engine/app/scraping/run.py`.
- **New admin page**: `/admin/ingestion` — per-source status/staged-pending/
  ingested-24h counts, plus the most recent staged signals and products,
  so "is the engine actually producing anything" is answerable by looking,
  not by trusting a claim. Backed by `GET /admin/ingestion`
  (`app/routers/admin_ingestion.py`).
- **What still isn't wired**: `staged_products`' richer fields (price,
  category, image) don't feed anything downstream yet beyond that admin
  page — no opportunity/trend evidence uses them. A real, separate design
  pass, not done by this table simply existing.

See `apps/ingestion-engine/README.md` for the full picture of that service
on its own.

See `../sprint-plan.md` for the full sprint-by-sprint plan and exit criteria.
