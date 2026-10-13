# Technical gaps

Audit of 2026-10-04, from evidence (AWS read-only checks, the server, CI, the repo, `npm audit`),
not from the old runbook list. Priority is for a pilot with a few paying clients: **High** = could
cause an outage, data loss or a security incident, **Medium** = hurts when it happens or slows the
team, **Low** = tidy up. "Fixed in code" means the change is committed but not live until deployed.

## High

| # | Gap | Evidence | State |
|---|---|---|---|
| 1 | **Critical vulnerability in Next.js 16.3.5** (remote code execution in the `next/og` image feature) | `npm audit`: 1 critical. The app does not use `next/og`, so it was not reachable through our code, but it must not stay | **Fixed in code**: 16.3.8, build, typecheck and lint pass; production dependencies now audit at 0. **Live**: pushed in `5b81c82`, Vercel deployed it |
| 2 | **No alarms.** If the server or database died, nobody would be told | CloudWatch: 0 alarms | **Code ready** (`infra/terraform/alarms.tf`: 7 alarms and an alert topic; `terraform plan` shows 8 to add, nothing destroyed). Needs `terraform apply` and an email address |
| 3 | **Database backups kept 1 day only** | RDS `BackupRetentionPeriod = 1` (a local override in `terraform.tfvars`; the code default is 7). Daily snapshots are being taken | **Code ready**: the same plan changes 1 to 7 in place, no downtime. Remove the override line when applying |
| 4 | **The server disk fills up over time** | 15 of 30 GB used after one day; 61 images (8.2 GB) unused; container logs had no size limit | **Fixed and live (deployed 2026-10-04)**: log rotation (30 MB per container, confirmed on the running containers) and `infra/deploy.sh` cleans up after each deploy. Disk now 52%: the build cache (4.9 GB, reclaimable) is kept for 3 days by design |
| 5 | **Redis lost its data on every container recreate** (daily paid-API budget counters, "collected today" markers, queued jobs) | Compose had no volume for Redis | **Fixed and live (deployed 2026-10-04)**: `appendonly` plus a volume, confirmed on the server. Redis was recreated once by that deploy, so that day's counters started from zero |
| 15 | **Search growth had the wrong sign.** DataForSEO lists months newest first; both connectors read them oldest first, so rising keywords showed as falling and the reverse. Found 2026-10-09 | Production stored camping gear at +84% in October (correct: -80%), snack box +49.6 (-33.5), outdoor jacket -31.5 (+46.7), checked against stored responses in S3. It fed the demand signal, the category rollup and the product insights panel. No test covered the calculation | **Fixed and deployed 2026-10-09** (commit `b87a90e`, server `00d691d`; 7 tests that fail if it returns). Both engines were recreated; the 67 cached keyword growth values were refreshed by hand the same day (56 changed sign, about $0.02: camping gear +84.4 to -79.5), so the product insights panel is right now and the demand signal and category rollup use the corrected values at the Monday 2026-10-12 run. The corrected number describes the past correctly but predicts the next quarter badly (`docs/SEARCH_DEMAND_MODEL_REPORT.md`) |
| 16 | **Two junk trends hold 99.7% of all signals, and every product matched them.** The embedding saw the platform label and the sentence around a search keyword, not the topic, and the join bar (0.65) sat at the level of unrelated pairs. Found 2026-10-11 from a screenshot of Relevant Trends showing "Instagram post: Thank you!..." | Production: 1,756 of 1,760 embedded signals sit in two trends, "Rugged Portable Speakers" (1,284 Google Trends sentences about unrelated products) and the Instagram one (466 everyday posts from 8 platforms). Using the search term that found each signal as the topic (1,551 signals, 71 topics): similarity told same-topic from different-topic pairs at 0.80 (1.0 perfect, 0.5 chance) on the stored text, 0.80 with only the label removed, 0.96 with the keyword sentence frames removed too. At 0.65 one group held 73% of all signals. Product matching compared a trend with a product description, where unrelated pairs average 0.59, so 99% of pairs cleared the 0.45 floor and the category credit (0.2) did the rest. With clean text at 0.80: 29 groups (pickleball paddles 46 signals, compression socks 44, cork yoga mats, slide sandals...), 89% of each group on its main topic; the right product scored 0.82-0.97 against its group, wrong ones 0.65-0.78 | **Fixed in code, committed locally, not pushed**: `app/signal_text.py` (embed topic words), join bar 0.80, and a meaning floor of 0.75 for product matches (`trend_product_min_semantic`); tested and mutation-checked. **Rebuild written, tested and RUN on production 2026-10-13**: `regroup_incoherent_trends` (`app/tasks/trend_cleanup.py`; a dry run unless `apply`) re-embeds every signal, retires a trend when under half its signals sit near its own centre, releases those signals for `detect_trends` to group again, and removes the clients' mappings to retired trends and expires the opportunities built on them (so a retired trend leaves `/trends/relevant` and the product pages). A read-only run on the production signals on 2026-10-12 (1,969 signals) would retire exactly the two blobs (1,481 signals at 0.02, 478 at 0.09) and keep Recovery Sandals (6 signals, 1.0). Run on the owner's go-ahead (the dry run matched, then it was applied): the two piles were retired (1,960 signals released), the scheduled jobs were then run once by hand, and 48 trends formed, 46 live after dedup (Running Socks 114 signals, Hiking Gear Demand 93, Wireless Earbuds 62, Pickleball Paddle Demand 58, Insulated Water Bottles 58); the client's Instagram opportunity expired and 15 open ones were scored. Still open: no "hide IGNORE by default" yet; the model-labelling call tries Gemini, fails and falls back to OpenRouter on every classify (relevance took 11 minutes for it); a few names are weak ("Sneakerhead and Kicks Review Content") |

## Medium

| # | Gap | Evidence | Suggested fix |
|---|---|---|---|
| 6 | **Secrets live only in `.env` files on the server.** Losing the server means re-entering every key | `apps/*/.env` are not in git (correct) and not stored anywhere else | Keep them in AWS Secrets Manager or SSM Parameter Store, fetched at deploy. Half a day |
| 7 | **No error tracking, and logs vanish when containers are recreated** | No Sentry or log shipping; Docker logs only | Ship container logs to CloudWatch Logs (the compose log driver) and add error tracking. Needs a decision on the tool |
| 8 | **Database memory is tight** | `FreeableMemory` dipped to about 124 MB on a 1 GB instance (db.t4g.micro) | The new memory alarm will say when it matters. Moving to db.t4g.small is a one-line Terraform change, about 12 USD a month, brief downtime |
| 9 | **Containers run as root** (api, forecasting, ingestion) | No `USER` in the Dockerfiles | Add a non-root user; needs testing because of model and cache folders |
| 10 | **No deploy tooling in the repo** (the procedure lived in one person's notes) | No script, no README section | **Fixed and live**: `infra/deploy.sh` and `infra/DEPLOY.md`, used for the 2026-10-04 deploy (migration check, health wait, cleanup) |
| 11 | **Nothing scanned Python dependencies** | The first real scan (2026-10-04, CI) found **78 known vulnerabilities in 9 packages** in the API: the sign-in library (PyJWT, 20), the web framework (Starlette, 14), the upload parser (python-multipart, 14), the HTTP client (urllib3, 12), the AI libraries (10), build tools | **Fixed in code 2026-10-05, not yet deployed**: FastAPI 0.142 (Starlette 1.7), PyJWT 2.15, python-multipart 0.0.32, urllib3 2.8, python-dotenv 1.2, current pip and setuptools. Result on the rebuilt production image: **0 known vulnerabilities, 12 accepted** (see below); 154 API tests and a 15-check real-server test (sign-in, CSV upload, CORS, rate limit) pass. The worker services got the same fixes (their urllib3 had been held back by the unmaintained `pytrends`; a small compatibility shim now allows the upgrade). CI now fails the build on any new API vulnerability |
| 12 | **Web app had no automated tests** | `apps/web` had no test runner | **Fixed in code 2026-10-05**: Vitest and Testing Library, 29 tests (the API wrapper's error handling and suspended-account sign-out, the formatters, and the price position card in every state), run in CI. Removing four behaviours on purpose failed four tests. Next: pages (catalogue, product) and a browser smoke test |
| 13 | **The server's disk has no snapshots** | 0 EBS snapshots | Low value today (code is in git, data is on RDS) but cheap; becomes important once the keys are only on the box (item 6) |
| 14 | **Each service image carries a copy of its `.env` file, secrets included.** Found 2026-10-09 when removing a setting from the server's `apps/api/.env` changed nothing until the image was rebuilt | The API Dockerfile does `COPY . .` and there is no `.dockerignore`, so `/app/.env` inside the image holds every key (`docker exec ... grep -c ^OPENROUTER_MODEL= /app/.env` returned 1 after the host file was edited); the app reads it through pydantic `env_file=".env"` as well as through the compose `env_file` | Add a `.dockerignore` that excludes `.env*` to the three apps; compose already passes the same file as environment variables. Test that every service (including the migrate service) still gets its settings before rolling it out; until then a changed `.env` needs `docker-compose up -d --build` of that service, not just a restart |

## Low or accepted for the pilot

- **Single server, no Multi-AZ database.** A deliberate pilot trade-off; the alarms (item 2) shorten the time to notice.
- **Secrets and Terraform state sit in a OneDrive-synced folder** (`.pem` key, state backups, password files, `.env` files). They are git-ignored and were never committed (checked), but they sync to your Microsoft account. Moving the project out of OneDrive, or excluding those files, is your decision.
- **6 high advisories in lint tooling** (`brace-expansion` in the ESLint dependencies). Not shipped to users; they clear when `eslint-config-next` moves.
- **Disk and memory of the server are not alarmed.** CloudWatch needs its agent for that; with logs capped and images cleaned (items 4 and 10) it is not urgent.
- **`GET /trends` pagination.** The old runbook listed this as open; it is built (200 per page, 1,000 maximum).

## Accepted dependency risks (decided 2026-10-05)

- **transformers and sentence-transformers** (the AI embedding libraries, 10 advisories). The embedding model is loaded from one fixed, trusted source, and the advisories concern untrusted model files and special tokenizers. The fixes are in a new major version, which can change the numbers every score is built on. Upgrade only after checking that the vectors stay identical; the CI scan lists them as ignored so any *new* advisory still fails the build.
- **pytest** (a test tool that is never deployed).
- **Tooling inside the ingestion service's Playwright base image** (filelock, virtualenv, oauthlib): not used at run time; the worker scans stay report-only until they show a clean result.
- **Dev-only npm advisories** in the lint tooling (not shipped).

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
