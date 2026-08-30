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

See `../sprint-plan.md` for the full sprint-by-sprint plan and exit criteria.
