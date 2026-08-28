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

```
cd infra
docker compose up
```

This brings up Postgres (with pgvector), Redis, the API, and a Celery worker.
The web app is run separately (`cd apps/web && npm install && npm run dev`)
so frontend iteration doesn't require a container rebuild.

## Status

Scaffolding stage — see repo issues / project notes for current build phase.
