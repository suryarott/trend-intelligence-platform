# Technical gaps

Audit of 2026-10-04, from evidence (AWS read-only checks, the server, CI, the repo, `npm audit`),
not from the old runbook list. Priority is for a pilot with a few paying clients: **High** = could
cause an outage, data loss or a security incident, **Medium** = hurts when it happens or slows the
team, **Low** = tidy up. "Fixed in code" means the change is committed but not live until deployed.

## High

| # | Gap | Evidence | State |
|---|---|---|---|
| 1 | **Critical vulnerability in Next.js 16.3.5** (remote code execution in the `next/og` image feature) | `npm audit`: 1 critical. The app does not use `next/og`, so it was not reachable through our code, but it must not stay | **Fixed in code**: 16.3.8, build, typecheck and lint pass; production dependencies now audit at 0. Goes live on the next push (Vercel deploys itself) |
| 2 | **No alarms.** If the server or database died, nobody would be told | CloudWatch: 0 alarms | **Code ready** (`infra/terraform/alarms.tf`: 7 alarms and an alert topic; `terraform plan` shows 8 to add, nothing destroyed). Needs `terraform apply` and an email address |
| 3 | **Database backups kept 1 day only** | RDS `BackupRetentionPeriod = 1` (a local override in `terraform.tfvars`; the code default is 7). Daily snapshots are being taken | **Code ready**: the same plan changes 1 to 7 in place, no downtime. Remove the override line when applying |
| 4 | **The server disk fills up over time** | 15 of 30 GB used after one day; 61 images (8.2 GB) unused; container logs had no size limit | **Fixed in code**: log rotation (30 MB per container) and `infra/deploy.sh` removes old images after each deploy. The first deploy with the script also clears the existing 8 GB |
| 5 | **Redis lost its data on every container recreate** (daily paid-API budget counters, "collected today" markers, queued jobs) | Compose had no volume for Redis | **Fixed in code**: `appendonly` plus a volume. Note: the deploy that introduces it recreates Redis once, which resets that day's counters (worst case a few cents of repeat collection) |

## Medium

| # | Gap | Evidence | Suggested fix |
|---|---|---|---|
| 6 | **Secrets live only in `.env` files on the server.** Losing the server means re-entering every key | `apps/*/.env` are not in git (correct) and not stored anywhere else | Keep them in AWS Secrets Manager or SSM Parameter Store, fetched at deploy. Half a day |
| 7 | **No error tracking, and logs vanish when containers are recreated** | No Sentry or log shipping; Docker logs only | Ship container logs to CloudWatch Logs (the compose log driver) and add error tracking. Needs a decision on the tool |
| 8 | **Database memory is tight** | `FreeableMemory` dipped to about 124 MB on a 1 GB instance (db.t4g.micro) | The new memory alarm will say when it matters. Moving to db.t4g.small is a one-line Terraform change, about 12 USD a month, brief downtime |
| 9 | **Containers run as root** (api, forecasting, ingestion) | No `USER` in the Dockerfiles | Add a non-root user; needs testing because of model and cache folders |
| 10 | **No deploy tooling in the repo** (the procedure lived in one person's notes) | No script, no README section | **Fixed in code**: `infra/deploy.sh` and `infra/DEPLOY.md` (migration check, health wait, cleanup, prints the previous commit) |
| 11 | **Nothing scans Python dependencies, and the web scan was manual** | CI had typecheck and lint only on the web side | **Fixed in code**: CI fails on a high or critical production npm advisory and runs `pip-audit` report-only. Make the Python one blocking after the first run |
| 12 | **Web app has no automated tests** (typecheck and lint only; the API has 123 tests) | `apps/web` has no test runner | Add a small Playwright smoke test for sign-in, catalogue and product page |
| 13 | **The server's disk has no snapshots** | 0 EBS snapshots | Low value today (code is in git, data is on RDS) but cheap; becomes important once the keys are only on the box (item 6) |

## Low or accepted for the pilot

- **Single server, no Multi-AZ database.** A deliberate pilot trade-off; the alarms (item 2) shorten the time to notice.
- **Secrets and Terraform state sit in a OneDrive-synced folder** (`.pem` key, state backups, password files, `.env` files). They are git-ignored and were never committed (checked), but they sync to your Microsoft account. Moving the project out of OneDrive, or excluding those files, is your decision.
- **6 high advisories in lint tooling** (`brace-expansion` in the ESLint dependencies). Not shipped to users; they clear when `eslint-config-next` moves.
- **Disk and memory of the server are not alarmed.** CloudWatch needs its agent for that; with logs capped and images cleaned (items 4 and 10) it is not urgent.
- **`GET /trends` pagination.** The old runbook listed this as open; it is built (200 per page, 1,000 maximum).

## What is not a gap (checked)

Database encrypted, private, deletion-protected, daily snapshots running; EC2 requires IMDSv2; TLS with
HSTS; auth endpoints rate limited; dev-login routes disabled outside local; secret files never entered
git history; CI green including migration downgrade and re-apply; no OS security updates pending;
restart policies on every container; dependencies pinned (4 exceptions out of 50).

## Needs your decision

1. Apply the Terraform plan (7 alarms, alert topic, backups 1 to 7 days) and which **email** should get the alerts.
2. Push and deploy the fixes marked "Fixed in code" (web security patch, compose, CI, deploy script).
3. Whether to move the database to db.t4g.small now or wait for the memory alarm.
4. Where secrets should live (item 6) and which error tracking tool (item 7).
