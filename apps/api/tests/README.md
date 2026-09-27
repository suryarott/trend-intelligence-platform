# API tests

These tests run against a real Postgres with every migration applied. They
cover RLS tenant isolation, lifecycle day counting, source families in trend
promotion, and evidence flowing from `staged_raw_signals` into `raw_signals`.
CI runs them on every push and pull request (`.github/workflows/ci.yml`), each
time on an empty database.

The suite **refuses to start** unless all three database URLs name a database
ending in `_ci` or `_test`, because the tests insert and delete rows.

## Running locally against the Docker stack

```bash
docker exec trend-intelligence-platform-postgres-1 psql -U postgres -c "DROP DATABASE IF EXISTS trend_intel_ci" -c "CREATE DATABASE trend_intel_ci"
```

```bash
docker exec -w /app -e DATABASE_URL_ADMIN=postgresql+asyncpg://postgres:postgres@postgres:5432/trend_intel_ci trend-intelligence-platform-api-1 python -m alembic upgrade head
```

```bash
docker exec -w /app \
  -e DATABASE_URL=postgresql+asyncpg://app_user:app_user_local_pw@postgres:5432/trend_intel_ci \
  -e DATABASE_URL_ADMIN=postgresql+asyncpg://postgres:postgres@postgres:5432/trend_intel_ci \
  -e DATABASE_URL_PLATFORM_ADMIN=postgresql+asyncpg://app_admin:app_admin_local_pw@postgres:5432/trend_intel_ci \
  trend-intelligence-platform-api-1 sh -c "pip install -q pytest==8.3.3 pytest-asyncio==0.24.0 && python -m pytest -q"
```

The forecasting and ingestion engines follow the same pattern. Their tests
connect as `app_forecasting` or `app_ingestion` through `DATABASE_URL`, and
seed data through `TEST_ADMIN_DATABASE_URL`, a superuser DSN for the same
`*_ci` database. Without `TEST_ADMIN_DATABASE_URL`, the ingestion engine runs
only its mock tests.

The older `scripts/*_smoke_test.py` files drive the running HTTP stack and
share the dev database. They're still useful for end-to-end checks, but they
leave rows behind. For example, a leftover "SMOKE TEST RELEVANCE" trend makes
`ingestion_detection_smoke_test` fail on a reused dev database. The tests here
don't share that problem.
