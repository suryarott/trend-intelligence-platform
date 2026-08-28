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

## Status

**Sprint 0 (Foundations) — complete.** Monorepo, docker-compose, DB schema
v0 (`organizations`, `users`, `roles`, `business_profiles`), Alembic
migrations, and RLS proven via the smoke test above. Auth is Clerk
(`CLERK_SECRET_KEY`) — token verification and the `set_tenant()` call per
request (see `app/db.py`) land in Sprint 1–2 alongside the onboarding flow.

See `../sprint-plan.md` for the full sprint-by-sprint plan and exit criteria.
