# Code quality review

**First read-only pass, 9 October 2026.** Findings below come from source/config inspection and the repository's documentation. I did not run tests, make code changes, inspect `.env` contents, or check the live AWS/Vercel environment. Severity reflects the potential impact and likelihood visible from the code, not a formal SLA.

## Findings

### P1 — Service Docker images can include local environment files

All three service Dockerfiles use `COPY . .` (`apps/api/Dockerfile:25`, `apps/ingestion-engine/Dockerfile:9`, `apps/forecasting-engine/Dockerfile:11`). There is no `.dockerignore` at the repository root or in those build contexts, and the three app-local `.env` files currently exist. `.gitignore` excludes `.env`, but Docker does not use `.gitignore` to filter its build context. If these files contain populated credentials, those values become part of the image filesystem/layers even though Compose separately injects them with `env_file`.

`docs/TECHNICAL_GAPS.md` already records this issue from the production image and recommends per-service `.dockerignore` rules. Do not treat Git exclusion as protection for image builds. The local `.env` files were not opened, so their contents are unknown in this review.

**Suggested fix:** exclude `.env*` (and other local-only secrets/artifacts) in each service's Docker build context; verify runtime config still arrives through Compose for API, worker, scheduler, and migration paths; rebuild and rotate any credentials that have already been embedded in distributable images.

### P2 — The platform-wide daily analysis spend limit is not a hard cap

`apps/api/app/pipeline.py:170-175` reads current platform spend, catches every error and substitutes `$0`, then checks whether adding a run fits the daily limit. This fail-open behavior is explicitly covered by a test at `apps/api/tests/test_onboarding_pipeline.py:739-749`; it keeps uploads moving when the cross-tenant spend read is unavailable, but permits new paid runs without enforcing the platform limit.

The check and reservation are also separate operations. Distinct organizations starting runs concurrently can all read the same previous total before any new `OnboardingRun` becomes visible to the others, then each reserve up to the per-run budget. The partial unique index only serializes runs within one organization (`apps/api/migrations/versions/0059_onboarding_runs.py:45`); it does not serialize the platform-wide budget. With the documented `$3` per-run and `$10` daily settings, enough concurrent organizations can exceed the intended daily cap.

**Suggested fix:** reserve against a single atomic platform budget row or use a database transaction/advisory lock that covers read-plus-reserve. Decide explicitly whether an unavailable guard should block paid work or use a separately bounded degraded-mode allowance. Add a concurrent multi-organization regression test when the fix is made.

### P2 — Alert deduplication rollback clears tenant scope and happens after delivery

`apps/api/app/tasks/alerts.py:147-165` sends the webhook/email before inserting the unique `(rule, opportunity)` history row. If another evaluator wins that unique-key race, the loser calls `db.rollback()` on the entire session. That rollback also removes the transaction-local `app.current_org` set once at `:67`. The handler then continues through more opportunities using a session with no tenant context. Because `alert_history` is `FORCE ROW LEVEL SECURITY` (`apps/api/migrations/versions/0012_alerts.py:27`), later writes in that run can fail RLS checks, and deliveries already sent before a flush cannot be rolled back. The schedule runs every two hours (`apps/api/app/worker.py:87-89`); overlapping/retried evaluations are the triggering condition described by the code's own race-handling comments.

**Likely impact:** duplicate notifications for a pair during overlap, followed by missing history rows or failed alert writes for later matching opportunities in the losing evaluation. The unique constraint prevents duplicate rows, but does not make the external delivery and database transaction atomic.

**Suggested fix:** isolate expected unique conflicts with a nested transaction/savepoint and re-establish tenant context after any full rollback; for delivery idempotency, claim the history key before sending or use a durable outbox/idempotency key so concurrent evaluators cannot both perform the external side effect. Add a two-evaluator concurrency test.

## Quality signals from CI and project configuration

- Web CI runs TypeScript typecheck, ESLint, a production dependency audit, and Vitest. The local `apps/web/package.json` exposes matching scripts.
- API CI runs an import smoke check, Python dependency audit, migrations from an empty database plus downgrade/re-apply of recent migrations, and pytest against a clean real PostgreSQL database.
- Ingestion and forecasting tests run against real PostgreSQL in CI. Their dependency scans use `continue-on-error: true` and are report-only, unlike the API and production web scans.
- `apps/api/pyproject.toml` configures Ruff's line length, but the CI workflow does not run Ruff, mypy, or Pyright. No coverage threshold is configured in the inspected workflow.
- The docs describe many tests and mutation checks, but this review did not execute any. The CI file is evidence of intended coverage, not evidence that the current local checkout passes it.

### Checks run for this pass

- `npm run lint` in `apps/web`: passed.
- `npm run typecheck` in `apps/web`: passed.
- Python Ruff availability check in the bundled runtime: Ruff is not installed (`No module named ruff`); no Python lint command was run.
- Tests: not run.

## Review boundary and next steps

This was a targeted pass, not a complete audit of every route, migration, connector, or UI screen. Highest-value follow-up is to fix or formally accept the three findings, then inspect role-gated admin routes, billing/provider spend paths, engine kill switches, data retention, and upload parsing. Run focused concurrency/security tests and configured lint/typecheck commands during that verification stage; no test results are claimed here.
