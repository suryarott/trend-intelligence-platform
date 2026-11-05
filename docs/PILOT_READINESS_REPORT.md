# Pilot readiness report

> ## Update 2026-10-25, evening: what was fixed after this report
>
> | Item | Now |
> |---|---|
> | B1 session secret | **Fixed and live** (PR #13): random `APP_JWT_SECRET` on the server, the settings refuse the default outside local; a token signed with the old secret gets 401 |
> | H1 email links | **Fixed and live**: `WEB_APP_URL=https://app.trendintel.org`; the API and both workers build links to it |
> | H3 PR #2 | **Fixed, merged and deployed** (2026-10-25, merge `0d41214`): rebased on `main` keeping its merge commits (its 8 files byte-identical to before); the DataForSEO poll inside `GET /pricing/overview` removed (it called DataForSEO for every pending reading inside the page request while the page re-reads every 6 s; the minute poller already does that), so the refresh only reads our database; tests added for the refresh. Server `34a6957 -> 0d41214`, Vercel deployed, CI on `main` green. Its 8 `fix/*` branches were deleted |
> | H4, H6 logs and disk snapshot | Built (PR #15, draft). **Blocked**: `terraform-cli` may not create IAM roles or log groups; the policy to add is in `infra/terraform/README.md`. Secrets stay in `.env` for the pilot (owner's decision); the 3 `.env.bak` files were deleted |
> | H5 restore drill | **Done**: the 07:05 snapshot restored to a temporary instance matched production and passed the RLS audit; deleted afterwards |
> | M1 trend names | **Corrected** (the junk trend was already retired) and **fixed** for new trends (PR #16) |
> | M3 rule v3.2 | Owner confirmed it stays live |
> | M4 team members | **Built** (PR #17): change role, remove (kept as "removed"), restore; immediate; never yourself |
> | M6 RLS audit in CI | **Done** (PR #16) |
> | M7 LLM cap | **Done** (PR #16): 2,000 hosted calls a UTC day |
> | L1, L3 | ECS agent disabled; `EBAY_CONNECTOR_ENABLED` removed |
> | Doc drift (section 5) | Updated in the docs PR of 2026-10-25 |
> | Still open, owner | B2 Clerk production instance, H2 Vercel plan, M8 Apify limit, M5 GitHub plan for branch protection, L4, L5, the IAM grant for PR #15 |
>
> | M9 digest end to end | **Done**: one digest generated for "Sporting Goods" and emailed (`email_status` sent) with 4 links to `https://app.trendintel.org` and none to localhost; the inbox itself was not opened by Claude |
>
> **Deployed 2026-10-25 ~19:25 UTC:** server `f6f5c67 -> 34a6957` (PRs #14, #16, #17 on top of #13), migrations ok, API healthy; Vercel deployed
> `34a6957`; CI on `main` green. PR #17's CI ran on exactly the merged tree. The sections below are the report as first written, with
> corrections marked "corrected".


Written 2026-10-25. Read-only review of the code on `main` (`d2fb666`), the production server, AWS and our own docs.
Nothing was changed, committed or deployed. No paid API was called.

How the evidence was gathered:
- Code: `graphify query` for orientation, then the source files cited below.
- Git and GitHub: `git fetch --all --prune`, `git branch -a --no-merged origin/main`, `gh pr list`, `gh run list`, the commit status API.
- Production: AWS SSM `send-command` on `i-077f31760dd0f9a4a` (us-east-2), read-only commands only. Secrets were checked as "set / not set"
  or as a true/false comparison; no secret value was printed.
- AWS read-only calls: `rds describe-db-instances`, `cloudwatch describe-alarms`, `sns list-subscriptions`, `ec2 describe-snapshots`,
  `secretsmanager list-secrets`, `s3 ls` on the raw archive.
- Public HTTP: `curl` against `https://api.trendintel.org` and `https://app.trendintel.org`.

Blocked checks: `ssm:DescribeParameters` is denied to the `terraform-cli` user; a first SSM attempt that wrapped the commands in base64 was refused
by the session's safety check and was re-run as plain commands. The Apify, Resend, Clerk and Vercel dashboards were not opened (no access from here).

---

## 0. Branches and production version

| Check | Result | Evidence |
|---|---|---|
| Local `main` = `origin/main` | Yes, `d2fb666` | `git rev-parse main origin/main` |
| PRs #1, #3 to #12 merged | Yes | `gh pr list --state all` |
| PR #2 `fix/consolidated-fixes` | **Open, 0 reviews**, 17 commits, 8 files, +1043 / -144. Merges cleanly into `main` (`git merge-tree`). 34 commits behind `main` | `gh pr view 2` |
| The 8 single-commit `fix/*` branches (dashboard, opportunities, pricing, research) | Not on `main`. Every one is contained in PR #2 (`git cherry` shows nothing left) | `git cherry origin/fix/consolidated-fixes origin/fix/<branch>` |
| `origin/claude/peaceful-hodgkin-acc171` | Not merged, 218 behind. Its fix (trend direction) was done again on `main` as `b87a90e` | `git cherry`, `git log --grep` |
| `origin/feature/ingestion-updates` | Not merged, 229 behind, 1 commit from 2026-09-18 | `git rev-list --count` |
| Local `feature/apify-weekly-counters` | Already merged (no upstream) | `git branch --merged origin/main` |
| Server code | `d2fb666`, branch `main`, clean apart from three `.env.bak-*` files | SSM `git log -1`, `git status --short` |
| Server database | Migration head `0090_scoring_rules_v3_2_draft`, same as the repo | migrate container log; `apps/api/migrations/versions/` |
| Server containers | api (healthy), worker, beat rebuilt 2026-10-25 03:21 UTC after PR #12. Both engines last rebuilt 2026-10-24 19:07 UTC; no engine file changed after that (`git diff --stat 500b999 origin/main -- apps/forecasting-engine apps/ingestion-engine` is empty) | SSM `docker ps -a` |
| Web app (Vercel) | Production deployment for `d2fb666` at 03:22 UTC; status `success` | GitHub deployments and commit status API |
| CI on `main` | Green for PRs #10, #11, #12 | `gh run list --branch main` |

**Conclusion:** every merged PR is live on the server and on Vercel. The only unmerged work worth keeping is PR #2. The two old branches can be deleted.

One process note: the deploy log is dated 03:21:56 UTC, while the CI run for `d2fb666` started 03:20:27 and took 4m12s. The deploy started
before CI finished. CI passed, but `infra/DEPLOY.md` says "CI must be green" first. Branch protection is not available on this private repo
on the current GitHub plan (`gh api .../branches/main/protection` returns 403 "Upgrade to GitHub Pro").

---

## 1. Architecture as built

### Services

| Service | Owns | Runs as |
|---|---|---|
| `apps/api` (FastAPI) | HTTP API for the web app; auth; all tenant data; scoring (relevance, opportunity, buy list); forecasts from clients' sales; pricing; emails; the API Celery worker and beat | containers `api`, `worker`, `beat`, `migrate` (`infra/docker-compose.aws.yml:60-162`) |
| `apps/ingestion-engine` | Collectors: Google Trends (pytrends + DataForSEO), DataForSEO keywords, Apify social, news RSS, Amazon search snapshots, Amazon reviews, Amazon Best Sellers, creator tracking. Writes `staged_raw_signals` and global snapshot tables | `ingestion-engine`, `ingestion-engine-beat` (`docker-compose.aws.yml:168-197`) |
| `apps/forecasting-engine` | Market-trend score, keyword volume refresh, seasonal outlook, keyword dynamics, category rollup, weekly demand signal, forecast outcomes | `forecasting-engine`, `forecasting-engine-beat` (`docker-compose.aws.yml:201-230`) |
| `apps/web` (Next.js) | Client app and admin console | Vercel |

The API asks the two engines for on-demand work over Redis (`apps/api/app/engines.py`, `docs/ONBOARDING_PIPELINE.md`).

### Data flow

1. Collectors run on their own beat (`apps/ingestion-engine/app/celery_app.py:25-61`). They search the clients' own phrases first; the API publishes
   these hourly into `collector_seed_keywords` (`apps/api/app/worker.py:58-60`, `app/tasks/client_keywords.py`).
2. Rows land in `staged_raw_signals`; the API's `run_ingestion_pipeline` (every 30 min, `worker.py:48-51`) runs ingest → detect → classify → dedup
   into `raw_signals` and `trends` (`app/tasks/detection.py`).
3. Every 2 hours, staggered: map products to trends (:00) → relevance (:15) → opportunities (:30) → purchase recommendations (:40) → alerts (:45)
   (`worker.py:68-90`).
4. Buy list = `purchase_recommendations` (`app/tasks/purchase_recommendation.py`), shown on `/buy-list` with CSV export.
5. Monday: forecasts and recommendations snapshotted at 02:30 UTC (`worker.py:126-130`) into the outcome ledger; `send_scheduled_reports` runs hourly and
   sends each org's digest at its own configured slot (`worker.py:91-97`, `app/tasks/reports.py`) through Resend (`app/email.py`).
6. A catalogue upload starts the onboarding run at once (`app/pipeline.py`, `docs/ONBOARDING_PIPELINE.md`).

```mermaid
flowchart LR
  subgraph Ingestion engine
    GT[Google Trends<br/>pytrends + DataForSEO] --> ST[(staged_raw_signals)]
    DFS[DataForSEO keywords] --> ST
    AP[Apify: Instagram, TikTok, YouTube] --> ST
    AMZ[Amazon snapshots / reviews / Best Sellers] --> SNAP[(amazon_* tables)]
    RSS[News RSS] --> NEWS[(news_articles)]
  end
  subgraph Forecasting engine
    MT[Market trend, volumes, seasonal outlook] --> KW[(keyword_* tables)]
  end
  subgraph API worker
    SEED[publish seed keywords hourly] --> CSK[(collector_seed_keywords)]
    CSK --> GT & DFS & AP & AMZ
    ST --> PIPE[ingest → detect → classify → dedup<br/>every 30 min]
    PIPE --> RS[(raw_signals)] --> TR[(trends)]
    TR --> MAP[map products :00] --> REL[relevance :15] --> OPP[opportunities :30] --> BUY[buy list :40] --> ALR[alerts :45]
    KW --> BUY
    BUY --> LED[Monday snapshot 02:30 → outcome ledger]
    BUY --> MAIL[Monday digest via Resend]
  end
  WEB[Next.js on Vercel] -->|HTTPS, app JWT| CADDY[Caddy TLS] --> API[FastAPI]
  API --> DB[(RDS Postgres 16 + pgvector)]
  PIPE & BUY & MT & ST --> DB
  API & PIPE --> S3[(S3 raw archive)]
  ALR & MAIL --> RESEND[Resend email]
```

### Schedules (UTC)

| Service | Jobs (file:line) |
|---|---|
| API beat | ingestion pipeline every 30 min; lifecycle 03:00; seed keywords :05 hourly; classify news :50; 2-hourly chain :00/:15/:30/:40/:45; reports hourly; review sentiment :20; source health and batch-job check every 10 min; batch summary 12:00; enrichment and price-check pollers every minute; stock-check poller every 2 min; forecast snapshot Mon 02:30; upside picks Mon 08:00; outcomes 03:20; demand sensing 06:40; Shopify orders every 6 h; Shopify stock 00:15 (`apps/api/app/worker.py:47-210`) |
| Ingestion beat | Google Trends every 3 h at :20; DataForSEO keywords 01/07/13/19:15; news every 6 h at :40; Apify social 07:30; social counters 14:00; Amazon snapshots 05:00; Amazon reviews 05:30; Best Sellers 06:00; creator tracking 15:00 (`apps/ingestion-engine/app/celery_app.py:25-61`) |
| Forecasting beat | ping every 5 min; market trend 01/07/13/19:00; product keyword refresh Mon 01:30; category popularity Mon 02:00; demand signal Mon 02:30; forecast outcomes Mon 03:00; keyword dynamics Mon 04:00; seasonal outlook 16th 03:30 (`apps/forecasting-engine/app/celery_app.py:30-88`) |

Production `job_runs` over the last 7 days shows every scheduled job running. Failures: `collect_google_trends` 6 of 56 runs (Google refusing
named keywords), `collect_social_counters` 1 of 7 (SSM query, 2026-10-25).

### Multi-tenancy

- Rule: a table with `organization_id` carries RLS + FORCE RLS + a policy; `organizations` and `roles` are roots; `audit_logs` is the one deliberate
  exception (`apps/api/scripts/rls_audit.py`).
- **Production check (2026-10-25):** `python -m scripts.rls_audit` inside the API container: "Audited 40 tenant table(s), 34 platform-wide table(s).
  All tenant tables carry RLS + FORCE RLS + at least one policy; no platform-wide table has RLS enabled."
- The API sets the tenant from the session token on every request (`app/auth/dependencies.py:29-52`, `set_tenant`).
- Platform-wide (no RLS) tables include `trends`, `raw_signals`, `keyword_market_trends`, `amazon_listing_snapshots`, `amazon_bestseller_snapshots`,
  `news_articles`, `collector_seed_keywords`, `platform_switches`, `job_runs`.
- `rls_audit.py` is not run in CI (`.github/workflows/ci.yml` has no step for it). CI runs `tests/test_tenant_isolation.py`, which covers `products` and
  `demand_signal_snapshots` only.

### Auth

- Sign-in: Clerk. The API verifies the Clerk token against `CLERK_ISSUER`'s JWKS (`app/auth/identity.py:60-85`), resolves the user in `users`, and
  issues its own HS256 app token holding `sub`, `org_id`, `role` (`app/auth/session.py:20-41`).
- Every request trusts `org_id` and `role` from that token (`app/auth/dependencies.py:36-46`). Only the org's suspended status is read from the database.
- Roles: `super_admin`, `platform_admin` (admin console); `client_admin`, `client_manager`, `viewer` (`dependencies.py:78-87`).
- Dev logins are gated to `ENVIRONMENT=local` inside the handler (`identity.py:93-94`, `107-108`). Production reports `"environment":"production"`.

### Deployment

| Part | As built | Evidence |
|---|---|---|
| App server | One EC2 `t4g.medium`, running since 2026-09-29, 21 days uptime, disk 54% of 30 GB | `ec2 describe-instances`, SSM `df`, `uptime` |
| Containers | docker-compose `infra/docker-compose.aws.yml`, profile `tls`; logs capped at 30 MB per container | `docker-compose.aws.yml:30-36` |
| Database | RDS `db.t4g.micro`, Postgres 16.15, 20 GB, encrypted, not public, deletion protection on, single AZ, 7-day backups, 9 snapshots | `rds describe-db-instances`, `describe-db-snapshots` |
| Redis | `redis:7-alpine`, append-only file on a volume | `docker-compose.aws.yml:38-56` |
| TLS | Caddy, Let's Encrypt, HSTS; API bound to 127.0.0.1:8000; real client IPs passed (`FORWARDED_ALLOW_IPS=*` with the port on localhost) | `infra/Caddyfile`; SSM `docker port`, `infra/.env` |
| Web | Vercel, production deploys from `main`. Two Vercel projects post statuses (`trend-intelligence-platform` and `trend-intelligence-platform-5bvx`) | commit status API |
| Raw archive | S3 `nexsys-pilot-raw-875699231251`, receiving data daily (e.g. 722 to 892 Gemini call objects a day, 2026-10-23 to 25) | `aws s3 ls` |
| Alarms | 7 CloudWatch alarms, all OK; SNS topic `nexsys-alerts` with a **confirmed** email subscription | `cloudwatch describe-alarms`, `sns list-subscriptions` |
| Job alerts | `admin_alerts`: 15 `job_failed` and 17 `daily_summary` rows, all with `emailed_at` set | SSM query |
| Deploy | `infra/deploy.sh`: fast-forward pull, compose check, build, migration check, health wait, cleanup. Manual rollback | `infra/deploy.sh`, `infra/DEPLOY.md` |
| Terraform | Backend `s3` (`infra/terraform/versions.tf:27`); local `terraform.tfstate*`, the `.pem` key and `rds-role-passwords.local.env` still sit in the OneDrive folder, all git-ignored (`git check-ignore -v`) | `ls infra/terraform` |

---

## 2. Tech stack

| Layer | Version | Evidence |
|---|---|---|
| Python | 3.12 (`python:3.12-slim`) for all three services | `apps/*/Dockerfile` |
| API | FastAPI 0.142.2, uvicorn 0.30.6, Pydantic 2.9.2, SQLAlchemy 2.0.35, asyncpg 0.29.0, Alembic 1.13.2, Celery 5.4.0, redis 5.0.8, pgvector 0.3.4, sentence-transformers 3.1.1, PyJWT 2.15.1, slowapi 0.1.9, httpx 0.27.2, boto3 1.43.104 | `apps/api/requirements.txt` |
| Ingestion engine | httpx 0.27.2, selectolax 0.3.21, lxml 6.1.3, Celery 5.4.0, pandas 2.2.3, pytrends 4.9.2 | `apps/ingestion-engine/requirements.txt` |
| Forecasting engine | Celery 5.4.0, pandas 2.2.3, pytrends 4.9.2, httpx 0.27.2 | `apps/forecasting-engine/requirements.txt` |
| Web | Next.js 16.4.3, React 19.2.8, @clerk/nextjs ^7.9.7, TanStack Query ^5.102.8, Recharts ^3.10.1, Tailwind 4, Vitest ^3.2.7 | `apps/web/package.json` |
| Database | Postgres 16 with pgvector (local image `pgvector/pgvector:pg16`; RDS 16.15) | `infra/docker-compose.yml:5`, RDS |
| Queue/cache | Redis 7 | compose |

External providers and the setting that switches each on (production value from SSM, 2026-10-25):

| Provider | Used for | Switch | Production |
|---|---|---|---|
| DataForSEO | keywords, Google Trends, clickstream, Google Shopping, Amazon search | `DATAFORSEO_CONNECTOR_ENABLED` (engines), `DATAFORSEO_LOGIN` (api) | on |
| Google Trends (pytrends) | free route for Trends | `GOOGLE_TRENDS_CONNECTOR_ENABLED` | on |
| Apify | social posts and counters, Amazon reviews, Best Sellers, creators | `APIFY_CONNECTOR_ENABLED`, `APIFY_PLATFORMS`, `SOCIAL_COUNTERS_ENABLED`, `AMAZON_BESTSELLERS_ENABLED`, `CREATOR_TRACKING_ENABLED`, Admin switches `amazon_reviews`, `amazon_bestsellers` | on (`instagram,tiktok,youtube`); counters, Best Sellers, creators on; reviews switch **off** |
| Amazon via DataForSEO | fast sellers, deals, rank | `AMAZON_SNAPSHOTS_ENABLED` + Admin switch `amazon_snapshots` | on |
| Gemini | all LLM steps | `LLM_PROVIDER=gemini`, `GEMINI_API_KEY`, `GEMINI_MODEL` | on, `gemini-3.8-flash` |
| OpenRouter | automatic backup | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `OPENROUTER_FALLBACK_MODELS` (`app/llm.py:1098-1120`) | key set; code defaults for models |
| Resend | alert, digest, invite emails | `RESEND_API_KEY`, `EMAIL_FROM_ADDRESS` | both set (`alerts@trendintel.org`) |
| Clerk | sign-in | `CLERK_ISSUER`, `CLERK_SECRET_KEY`, web `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | **development instance** (`relaxing-impala-1613.clerk.accounts.dev`, `sk_test`, `pk_test`) |
| Shopify | orders and stock | `SHOPIFY_APP_CLIENT_ID/SECRET`, `INTEGRATION_ENCRYPTION_KEY` | set; whether any store is connected: Unverified (tenant table) |
| News RSS | `/news` | `NEWS_CONNECTOR_ENABLED` (default true) | on |
| S3 | raw archive | `RAW_ARCHIVE_BUCKET` | on (objects arriving) |

Leftover setting: `EBAY_CONNECTOR_ENABLED=true` is still in the server's ingestion `.env`; eBay was removed on 2026-10-03 and the code no longer reads it.

---

## 3. Feature inventory

Status: **live** = deployed and running or on; **built-but-off** = deployed, switched off; **partial** = live with a named gap; **documented-only** = in docs, not in code.

| Feature | Where in code | Status | Evidence |
|---|---|---|---|
| Sign-up, sign-in (Clerk → app token) | `app/routers/auth.py`, `app/auth/*` | partial | Works on a Clerk development instance (§4 B2); app token secret is the code default (§4 B1) |
| Tenant isolation (RLS) | migrations, `app/db.py::set_tenant` | live | `rls_audit` on production: 40 tenant tables OK |
| Onboarding wizard (industries, market, price position) | `apps/web/app/onboarding`, `app/routers/business_profiles.py` | live | route and pages exist |
| Catalogue upload (incl. supplier, stock, lead time, MOQ, unit cost) | `app/catalog_fields.py`, `app/routers/products.py` | live | migrations 0082, 0088 applied |
| Analysis on upload | `app/pipeline.py`, `app/tasks/onboarding.py` | live | switch `onboarding_analysis` = on |
| Team invites | `app/routers/team.py:84,95,128` | partial | list, invite, revoke only; no remove-member or change-role route |
| Trends Explorer, Product Opportunities | `app/routers/trends.py`, `opportunities.py` | live | 46 validated trends (production) |
| Discover (rising searches, Amazon fast sellers, buyer sentiment) | `app/routers/discovery.py`, `app/fast_sellers.py`, `app/sentiment.py` | live; sentiment built-but-off | `amazon_reviews` switch off |
| Best Sellers charts | `app/routers/bestsellers.py`, engine `connectors/amazon_bestsellers.py` | live | `AMAZON_BESTSELLERS_ENABLED=true`, switch on, job ran 7 of 7 days |
| Deals (competitor discounts, deal-driven demand) | `app/deals.py`, `app/routers/deals.py`, `apps/web/app/deals` | live | route registered (`app/main.py`), nav tab under Pricing |
| Pricing (competitor prices, price events, CSV) | `app/routers/pricing*.py`, `app/price_events.py` | live | `plan_price_checks` 163 ok runs in 7 days |
| Keywords and Amazon rank of own listings | `app/routers/keywords.py`, `app/rank_tracking.py` | live (Amazon); Google rank: Unverified | files present |
| Market Research | `app/routers/research.py` | live | nav entry |
| News | `app/routers/news.py`, `app/tasks/news.py` | live | `collect_news` 28 ok, `classify_news` 167 ok |
| Buy list (supplier, on order, unit cost, stock age, warnings) | `app/tasks/purchase_recommendation.py`, `app/purchase_orders.py`, `app/stock.py` | live | migrations 0085-0089 applied |
| Scoring rule v3.2 (forecast shape, service level) | migration 0090, `purchase_recommendation.py` | live | **v3.2 active**, published 2026-10-25 04:06 UTC (`scoring_rules`, `audit_logs`) |
| Forecasts df-2, early read, look-alikes, stockouts | `app/demand_forecast.py`, `app/lookalikes.py`, `app/stockout_detect.py` | live | `snapshot_forecasts` ran |
| Outcome ledger and Scorecard, uplift check, warning outcomes | `app/outcome_ledger.py`, `app/outcomes.py`, `app/warning_outcomes.py` | live, no scored data yet | first verdicts need weeks (`docs/OUTCOME_LEDGER.md`) |
| Accuracy record (admin, Monday email) | `app/routers/admin_pilot_metrics.py:214-236` | live, hidden below minimums | code |
| Demand sensing alerts | `app/tasks/demand_sensing.py` | live | `sense_demand` 7 ok |
| Alerts (email, webhook with SSRF guard) | `app/tasks/alerts.py`, `app/webhook_safety.py` | live | `evaluate_alerts` 84 ok |
| Weekly digest email | `app/tasks/reports.py` | partial | links built from `WEB_APP_URL` or the first CORS origin, which is `http://localhost:3000` in the worker (§4 H1) |
| Shopify orders and stock sync | `app/connectors/shopify_app.py`, `app/tasks/shopify_sync.py` | built; connected stores Unverified | app credentials set; `sync_shopify_inventory` ran ok |
| Amazon seller sales import | none | documented-only | `docs/IMPROVEMENT_PLAN_2026-10.md` item 6 |
| PDF reports | none | documented-only | `docs/PILOT_RUNBOOK.md` §4 |
| Admin: sources, switches, monitoring, batch alerts, pilot metrics, creators, scoring rules, data sufficiency, trend review | `app/routers/admin_*.py`, `apps/web/app/admin/*` | live | routes and pages present |
| Scraping service | moved to its own repository | not in this repo | `infra/DEPLOY.md` "Scraping service" |
| Multi-market (US / IN, one market per server) | `apps/ingestion-engine/app/config.py:162-187`, `apps/api/app/config.py:221` | built; production US (default) | `MARKET` not set on the server |

---

## 4. Gaps before pilot launch

Severity: **Blocker** = must close before a pilot brand signs in; **High** = close before or in week 1; **Medium** = during the pilot; **Low** = tidy up.

| # | Gap | Severity | Evidence | Fix | Owner | Effort |
|---|---|---|---|---|---|---|
| B1 | **Production signs session tokens with the code's default secret.** Anyone who knows that string (it is in the repo) can mint a token for any `org_id` and any role, including `platform_admin`. RLS does not help: the tenant comes from the token | `app/config.py:116` default; `app/auth/session.py:20-41` signs with it; `app/auth/dependencies.py:36-46` trusts `org_id`/`role`. SSM in api, worker and beat: `app_jwt_secret == <code default>` → `True`. `APP_JWT_SECRET` is in neither `apps/api/.env` nor `infra/.env` | Generate a random 64-byte secret, set `APP_JWT_SECRET` in the server's `apps/api/.env`, run `infra/deploy.sh` (every session is signed out once). Add a start-up check that refuses the default when `ENVIRONMENT != local`, with a test | engineering (owner says when) | 1-2 h |
| B2 | Production sign-in runs on a Clerk development instance (100-user cap, "Development mode" banner, not supported for live use) | Server `CLERK_ISSUER=https://relaxing-impala-1613.clerk.accounts.dev`, `CLERK_SECRET_KEY` starts `sk_test`; `app.trendintel.org/login` loads `pk_test` | `docs/PILOT_RELEASE_CHECKLIST.md` §2: production instance, DNS CNAMEs, Google OAuth client, Vercel and server keys, redeploy | owner (Clerk, DNS, Google Cloud), then engineering | half a day + DNS wait |
| H1 | Links in the Monday digest and admin alert emails point to `http://localhost:3000` | `app/email.py:35-38` uses `WEB_APP_URL`, else the first CORS origin. `WEB_APP_URL` is not set; compose sets `CORS_ALLOWED_ORIGINS` only for `api` (`docker-compose.aws.yml:96`). SSM: worker and beat `cors=http://localhost:3000`, `web_app_url_set=False`. Digests and alerts are sent by the worker | Set `WEB_APP_URL=https://app.trendintel.org` in `apps/api/.env`, recreate | engineering | 15 min |
| H2 | Vercel plan may be Hobby (non-commercial use only) | `infra/terraform/README.md:452-456` says move to Pro before clients log in. **Unverified**: the Vercel team plan was not checked | Confirm the plan in the Vercel dashboard; upgrade to Pro. Also remove the duplicate project if unused (`trend-intelligence-platform` and `-5bvx` both deploy) | owner | 15 min |
| H3 | PR #2 unreviewed (8 UI fixes the owner asked for). *Fixed, merged and deployed 2026-10-25 (see the update at the top)* | `gh pr view 2`: 0 reviews, merges cleanly, 34 behind `main` | Review, rebase, run web tests, merge, deploy; then delete the 8 `fix/*` branches and the two stale branches | engineering + owner review | 2-3 h |
| H4 | No error tracking; logs are lost when a container is recreated | compose uses the `json-file` driver only; no Sentry or CloudWatch Logs in any requirements file (`grep`) | Ship container logs to CloudWatch Logs (compose `awslogs` driver) and add error tracking | owner picks the tool, engineering | 1 day |
| H5 | Backups never restored | `docs/FEATURE_REGISTER.md` "RDS deletion protection" row: next gate "Run the restore drill". No record of a drill. **Unverified** | Restore the latest snapshot to a temporary instance, run `rls_audit` and row counts, delete it | engineering | 2 h |
| H6 | App secrets live only in `.env` files on one server; three `.env.bak-*` copies sit beside them; no EBS snapshot | Secrets Manager holds only the RDS master secret (`list-secrets`); `ec2 describe-snapshots` = 0; SSM `git status` shows the `.bak` files | Put the app keys in Secrets Manager or SSM Parameter Store, fetched at deploy; delete the `.bak` files; enable a weekly EBS snapshot | engineering | half a day |
| M1 | Weak trend names, and nothing stopped a copied post becoming a trend name | **Corrected 2026-10-25:** the "Instagram post: Thank you!…" trend is NOT live: it was retired on 2026-10-13 (status `merged`, 0 signals, no mappings, its 2 opportunities expired); this report first read it with a filter on `merged_into_id` instead of `status`. Live weak names: "Sneakerhead and Kicks Review Content", "Cricket Fandom and Gear Trends", "T-Shirt Fashion & Apparel Trends", "Owala FreeSip Water Bottle Deals". The dry run of `regroup_incoherent_trends` (2026-10-25) would retire 0 trends | **Fixed** (PR #16): a new trend needs a model title of 1-6 words with no label or quotes, else it waits for a later run. Existing names unchanged | engineering | done |
| M2 | Trend coverage leans on one source | `raw_signals` last 7 days: google_trends 1,180, apify_instagram 61, apify_youtube 22, dataforseo_keywords 12, apify_tiktok 9. 46 validated trends: 23 DECLINING, 21 EMERGING, 1 PEAK, 1 DORMANT, 0 ACCELERATING (corrected 2026-10-25: the first count included retired trends) | Watch Admin → Trends for two weeks against the plan's target (20 live trends in the pilot categories, each from 2+ source types, `docs/IMPROVEMENT_PLAN_2026-10.md` item 5); widen the Apify keyword pool if it stays thin | engineering + owner (budget) | ongoing |
| M3 | Rule v3.2 is live before any comparison with v3.1 | `scoring_rules`: v3.1 published 2026-10-24 23:42, v3.2 published 2026-10-25 04:06 (audit `scoring_rules.publish`). `FEATURE_REGISTER.md` row "Quantities from the forecast's shape" gates publishing on the Scorecard per-version split, which has no scored data yet | Owner confirms v3.2 was intended; check two real SKUs' quantities against v3.1 by hand before the first brand | owner | 1 h |
| M4 | Team page cannot remove a member or change a role | `app/routers/team.py`: only `GET ""`, `POST /invites`, `DELETE /invites/{id}` | Add remove-member and change-role (client_admin only, audited), or accept for the pilot and do it in the database | engineering / owner decision | 1 day |
| M5 | Deploys can start before CI finishes; no branch protection | deploy log 03:21:56 vs CI 03:20:27 + 4m12s; protection API 403 on the current plan | Run `deploy.sh` only after `gh run watch` shows green; or GitHub Pro for protection | engineering / owner (plan) | 15 min |
| M6 | The structural RLS audit is not in CI | `rls_audit.py` not referenced in `.github/workflows/ci.yml` | Add `python -m scripts.rls_audit` after migrations in the API CI job | engineering | 30 min |
| M7 | No spend cap on LLM calls | Gemini ~720-890 calls a day (S3 `api/llm_gemini/`); budgets exist for onboarding ($3/run, $10/day), Apify ($18/month), DataForSEO keywords (500/day), Amazon (100 searches/day) in `apps/*/app/config.py`, none for the LLM | Add a daily call ceiling in `app/llm.py`, recorded as a skipped paid call like the others | engineering | 2 h |
| M8 | Apify account limit vs planned spend | `docs/PILOT_PLAN.md` §4: limit $19, plan $49; `APIFY_MONTHLY_BUDGET_USD=18` on the server. Best Sellers and creator tracking are now on, which add Apify spend. **Unverified**: account usage | Owner checks Apify usage and raises the limit; raise `APIFY_MONTHLY_BUDGET_USD` with it | owner | 15 min |
| M9 | Client-facing digest delivery not seen end to end | Admin emails are delivered (32 of 32 `admin_alerts` have `emailed_at`). Client digests live in tenant tables, not read. **Unverified** | After H1, schedule a digest for the "ZZ Pipeline Test" org and open the email | engineering | 30 min |
| L1 | `ecs-agent` container crash-loops on the server | SSM: `amazon/amazon-ecs-agent:latest` "Exited (1) 12 seconds ago"; `systemctl is-enabled ecs` = enabled | `systemctl disable --now ecs` (nothing here uses ECS) | engineering | 10 min |
| L2 | `collect_google_trends` fails in about 1 run in 9 | 6 failed of 56 in 7 days, errors list refused keywords | Accepted: DataForSEO covers client keywords; keep the alert | — | — |
| L3 | Stale settings and branches | `EBAY_CONNECTOR_ENABLED=true` on the server; branches `claude/peaceful-hodgkin-acc171`, `feature/ingestion-updates` | Remove the line; delete the branches | engineering | 10 min |
| L4 | Secrets and Terraform state in a OneDrive-synced folder | `infra/terraform/`: `.pem`, `terraform.tfstate*`, `rds-role-passwords.local.env` (git-ignored) | Move out of OneDrive, or exclude; delete local state now that the S3 backend is live | owner | 15 min |
| L5 | Database memory tight | `db.t4g.micro` (1 GB); memory alarm OK today | Wait for the alarm or move to `db.t4g.small` | owner | 10 min |

### The known items, re-verified

| Item | Finding |
|---|---|
| Production sign-in on a Clerk development instance | **Still true** (B2) |
| `RESEND_API_KEY` on the server | **Set**, with `EMAIL_FROM_ADDRESS=alerts@trendintel.org`; admin emails are being sent. Email links are broken (H1) |
| PR #2 unreviewed | **Still open, 0 reviews**, merges cleanly (H3). *Fixed, merged and deployed later the same day: see the update at the top* |
| Gemini → OpenRouter fallback | Code: `_FallbackLLMClient` (`app/llm.py:1098-1120`). Production: OpenRouter answered 12, 6 and 7 calls on 2026-10-23/24/25 against 889, 892 and 722 Gemini calls (S3 object counts). Gemini answers about 99% of calls; the "fails on every classify" note is out of date |
| Weak trend names | **Still present** (4 live names, M1); no junk name is live (corrected 2026-10-25) |
| `INGESTION_QUERY_CATEGORIES`, `AMAZON_BESTSELLERS_ENABLED` | Server: `INGESTION_QUERY_CATEGORIES=home,tech_accessories,pet_supplies,fitness_wellness`; `AMAZON_BESTSELLERS_ENABLED=true` and the Admin switch `amazon_bestsellers` on. Code defaults are `generic` and `false` (`apps/ingestion-engine/app/config.py:135,165`) |

### Checked and fine

- CORS: preflight from `https://app.trendintel.org` → allowed; from another origin → 400 (curl).
- Rate limits: 200/min per client IP for every route (`app/rate_limit.py:14`, `SlowAPIMiddleware` in `app/main.py:54-56`), tighter on the 4 auth
  routes (`app/routers/auth.py`); real client IPs reach the API (proxy headers).
- API docs closed in production (`/docs` → 404). HSTS on.
- Images run as user `app` and carry no `/app/.env` (SSM).
- Dependency audits run in CI (`npm audit --omit=dev --audit-level=high`, `pip-audit`), and CI is green.
- Backups 7 days, alarms OK and delivered, Redis persisted, deploy script checks migrations and health.

---

## 5. Doc drift

The code and production win. Each line: where, what it says, what is true.

| Doc | Says | True (evidence) |
|---|---|---|
| `docs/PILOT_RELEASE_CHECKLIST.md` §1 | 9 commits since `05dbb32` await deploy | All deployed; server at `d2fb666`, migration 0090 |
| `docs/PILOT_RELEASE_CHECKLIST.md` §3 | Best Sellers on/off is an open decision | On (`AMAZON_BESTSELLERS_ENABLED=true`, switch on) |
| `docs/PILOT_RELEASE_CHECKLIST.md` §3 | Confirm `RESEND_API_KEY` is set | Set; admin emails delivered |
| `docs/TECHNICAL_GAPS.md` #9, #14 | "Fixed in code, not deployed" | Live: container user `app`, no `/app/.env` |
| `docs/TECHNICAL_GAPS.md` #16 | Rebuild "committed locally, not pushed"; Gemini fails and falls back on every classify | On `main` and run; Gemini answers ~99% of calls |
| `docs/TECHNICAL_GAPS.md` "Needs your decision" 1-2 | Apply alarms/backups; push fixes | Done: 7 alarms OK, 7-day backups, fixes live |
| `docs/PILOT_PLAN.md` §2, §9 | 3 validated trends; alarm subscription PendingConfirmation; team invites not built | 46 validated trends; subscription confirmed; invites built (`app/routers/team.py`) |
| `docs/PILOT_PLAN.md` §3, `docs/NEXT_MARKETS.md` | US-only, United States hard-coded in each collector | Collectors read a per-market profile (US, IN) from `MARKET` (`apps/ingestion-engine/app/config.py:162-187`); one market per server (`infra/DEPLOY.md` "Switching the market"). The data tables are still keyed by phrase without a market |
| `docs/PILOT_RUNBOOK.md` §1 | Dev-login returns 404 in production | Returns 422 to an empty POST (body validated first); the 404 guard is inside the handler (`identity.py:93`). Still closed |
| `docs/PILOT_RUNBOOK.md` §3 | `STUB` status for Google Trends/Reddit/web scraping | Reddit and the web scraper were removed |
| `docs/PILOT_RUNBOOK.md` §4 | Shopify connector disabled pending a Partner account; Clerk never exercised | Shopify app OAuth built and its credentials are on the server; Clerk sign-in is in use (dev instance) |
| `docs/FEATURE_REGISTER.md` (rows dated 2026-10-25) | Dated stock counts, orders on the way, Scorecard fixes, unit cost, stock warnings, uplift check, df-2: "Built, not deployed" | Deployed; migrations 0085-0090 applied |
| `docs/FEATURE_REGISTER.md` rule v3.2 / v3.1 rows | v3.2 "inactive until published"; v3.1 features "off until v3.1 is published" | v3.1 published 2026-10-24 23:42, v3.2 published 2026-10-25 04:06 and active |
| `docs/FEATURE_REGISTER.md` Best Sellers row | "NOT pushed or deployed; off" | Live and on |
| `docs/FEATURE_REGISTER.md` Scraping service row | "DEPLOYED and running on the app server" | Moved to its own repository 2026-10-15; no container on the server (`infra/DEPLOY.md`, `docker ps`) |
| `docs/FEATURE_REGISTER.md` Email row | Partial, domain verification pending | Sending works (admin alerts delivered) |
| `docs/FEATURE_REGISTER.md` Web app row | "Working (local)", Vercel free plan admin-only | Live on Vercel production; plan Unverified |
| `docs/FEATURE_REGISTER.md` Trend detection row | Production holds the two blob trends; not pushed | Rebuilt; the blob and junk trends were retired on 2026-10-13 (corrected) |
| `docs/FEATURE_REGISTER.md` Ops rows | Alarm email PendingConfirmation; all Apify platforms off | Confirmed; Apify on for instagram, tiktok, youtube |
| `docs/FEATURE_REGISTER.md` Pet Supplies row | Next gate: set `INGESTION_QUERY_CATEGORIES=home,tech_accessories,pet_supplies` | Set, with `fitness_wellness` |
| `docs/FEATURE_REGISTER.md` header | Last full review 2026-09-27; every owner unassigned | Many rows updated since; owners still unassigned |
| `docs/ONBOARDING_PIPELINE.md` "Not built" | Sentiment is planned, not built | Built (Amazon reviews), switch off |
| `docs/IMPROVEMENT_PLAN_2026-10.md` "Today" sections | No supplier field; 15 menu entries; no rank tracking; no pooled accuracy; Best Sellers off | Supplier (migration 0082), menu of 12 in groups (`apps/web/lib/nav.ts`), `app/rank_tracking.py`, accuracy record (`admin_pilot_metrics.py:214`), Best Sellers on |
| `docs/DATA_ACQUISITION_TIERS.md` DataForSEO row | Merchant/SERP APIs (Amazon, Google Shopping) "explicitly held back" | Used: S3 prefixes `dataforseo_merchant_*`, `dataforseo_amazon` |
| `docs/DATA_ACQUISITION_TIERS.md` 2026-10-12 section | Scraping through `apps/scraping-service` | Moved out of this repository 2026-10-15 |
| `docs/DATA_STORAGE_MAP.md` | AI models include Anthropic; scraping service row; Best Sellers off | Anthropic removed 2026-10-08; scraping service gone; Best Sellers on. New prefixes not listed: `dataforseo_keyword_dynamics`, `dataforseo_keyword_suggestions` |
| `docs/FORECASTING_ENGINE_PLAN.md` header | "Planning draft. Nothing in this doc is built yet" | The forecasting engine runs 8 scheduled jobs (`apps/forecasting-engine/app/celery_app.py`) |
| `apps/forecasting-engine/README.md` | Jobs are "all on Mondays" | Market trend every 6 h, seasonal outlook on the 16th, ping every 5 min (`celery_app.py:35-66`) |
| `apps/web/README.md` | Next.js 15, Framer Motion, 22 routes incl. `/admin/ingestion`, `/admin/targets`, `/admin/quarantine`, `/admin/agents` | Next.js 16.4.3; framer-motion removed; those admin routes do not exist (`apps/web/app/admin/`) |
| `apps/ingestion-engine/README.md` Apify section | Platforms incl. Reddit, X, Pinterest, Threads | Production runs instagram, tiktok, youtube on client keywords only. Code default `APIFY_PLATFORMS` still lists all 7 (`config.py:57`) |
| `infra/terraform/README.md` §Alarms | `terraform-cli` cannot create SNS topics; until confirmed, alarms notify no one | Topic exists, subscription confirmed |
| `infra/DEPLOY.md` | CI green before deploy | Last deploy started before CI finished (process, see M5) |

---

## 6. Launch plan

### Engineering, in order

1. **B1** Set a real `APP_JWT_SECRET`, add the start-up guard and its test, deploy. Same deploy: **H1** `WEB_APP_URL`, remove `EBAY_CONNECTOR_ENABLED`, delete `.env.bak-*`.
2. **H3** Review and merge PR #2; delete merged and stale branches.
3. **M1** Retire the junk trend (dry run first) and add the trend-name check.
4. **M6** Add `rls_audit` to CI. **M7** LLM daily ceiling.
5. **H5** Restore drill. **H6** Secrets to Parameter Store or Secrets Manager; EBS snapshot.
6. **H4** Log shipping and error tracking once the tool is chosen.
7. **L1** Disable the ECS agent.
8. **M9** One real digest to the test org; check the links land on `app.trendintel.org`.
9. Update the docs in §5 (start with `FEATURE_REGISTER.md`, `PILOT_PLAN.md` §9, `TECHNICAL_GAPS.md`).

### Owner

1. **B2** Clerk production instance, DNS records, Google OAuth client, keys in Vercel and the server.
2. **H2** Vercel plan to Pro; remove the unused duplicate project.
3. **M3** Confirm v3.2 should be the live rule.
4. **M8** Apify usage and limit ($49 planned).
5. Pick the 3-5 brands and 1-2 categories (`docs/PILOT_PLAN.md` §10).
6. Error-tracking tool choice (H4); where secrets live (H6); team-member removal now or later (M4).
7. L4 and L5 when convenient.

### Go / no-go for the first pilot brand

- [ ] `app_jwt_secret` on the server is not the code default (SSM check returns `False`), and the start-up guard is deployed.
- [ ] Sign-in page shows no "Development mode"; server `CLERK_SECRET_KEY` starts `sk_live`.
- [ ] A new test sign-up on production completes onboarding, uploads a catalogue, sees a finished analysis, and invites a second user who lands in the same org.
- [ ] A digest email reaches a real inbox and its links open `https://app.trendintel.org`.
- [ ] `rls_audit` passes on production after the last deploy.
- [ ] Vercel plan allows commercial use.
- [x] PR #2 merged or explicitly deferred. (Merged and deployed 2026-10-25.)
- [ ] Junk trend retired; trend count in the chosen categories reviewed.
- [ ] Apify limit covers the plan; Admin → Sources switches match the plan.
- [ ] Restore drill done once.
- [ ] Owner has confirmed rule v3.2.

---

## Summary

- **Not ready.** Production is current (`d2fb666`, migration 0090, Vercel `d2fb666`), but two items block a real brand.
- Blocker 1: session tokens are signed with the code's default secret, so tokens for any tenant or admin can be forged (§4 B1).
- Blocker 2: sign-in runs on a Clerk development instance (§4 B2).
- Blocker 3 (High, cheap): Monday digest and alert links point to `http://localhost:3000` (§4 H1).
- Next action: set `APP_JWT_SECRET` and `WEB_APP_URL` on the server and redeploy today; the owner starts the Clerk production instance.
