# Deploying the India copy (Option A, decided 2026-10-28)

India runs beside the US on the same server, after resizing it from t4g.medium (4 GB) to **t4g.large (8 GB, about +$25 a month)**: the server
used 2.8 of 3.8 GB, and India's worker loads its own embedding model. Same code and accounts; India has its **own database** (`trend_intel_in`
on the same `nexsys-pilot` RDS instance), its **own Redis indexes** (3, 4, 5), its **own settings files** (`apps/*/.env.in`, `MARKET=IN`) and its **own
API domain**. Files: `infra/docker-compose.india.yml`, `infra/Caddyfile.with-india`, `infra/india/make_env.sh`, `apps/api/scripts/create_database.py`.
`infra/deploy.sh` includes the India copy automatically once `apps/api/.env.in` exists on the server.

| | US (unchanged) | India |
|---|---|---|
| Web app | https://app.trendintel.org | https://in.trendintel.org |
| API | https://api.trendintel.org | https://api-in.trendintel.org |
| Database | `trend_intel` | `trend_intel_in` (same RDS instance) |
| Containers | `api`, `worker`, `beat`, engines | the same names with `-in` |

## 1. Owner steps

1. **DNS: two records** at your domain provider:
   - API: type **A**, name **`api-in`**, value **`18.217.85.229`** (the server's fixed Elastic IP; the resize keeps it).
   - Web app: add **`in.trendintel.org`** to the India Vercel project (step 2). Vercel then shows the record to add, usually a **CNAME** `in` → `cname.vercel-dns.com`.
2. **A Vercel project for India.** Create it from the same repository, root `apps/web`, like the US project. Copy every environment variable from the US
   project, then change two:
   - `NEXT_PUBLIC_MARKET` = `IN`
   - `NEXT_PUBLIC_API_URL` = `https://api-in.trendintel.org`

   Deploy it, and add the domain `in.trendintel.org`.
3. **Sign-in.** The India API uses the same Clerk application as the US (same keys in `.env.in`), so the same sign-in works. The production Clerk
   instance (`docs/PILOT_RELEASE_CHECKLIST.md` section 2) is still needed before paying clients in either market. Nothing to add in Clerk for
   `in.trendintel.org`: the API checks the token itself and the allowed web addresses are the server's CORS setting (`CORS_ALLOWED_ORIGINS_IN`, step 2.3).
4. **Your admin account on India** (after the deploy). India has its own user list. Run once on the server, with your Clerk email:
   `docker-compose -f docker-compose.aws.yml -f docker-compose.india.yml exec api-in python -m scripts.create_platform_admin you@example.com`

## 2. Deploy steps (Claude, on the owner's go-ahead)

1. Push `feat/india-v1`, open the pull request, merge to `main` once CI is green.
2. **Resize:** in `infra/terraform`, `terraform apply` (the plan of 2026-10-28: `instance_type t4g.medium -> t4g.large`, updated in place, 0 added,
   0 destroyed). The server stops and starts: **US downtime of a few minutes**. Docker and every container start again by themselves.
3. On the server, in `infra/.env`, add:
   - `API_DOMAIN_IN=api-in.trendintel.org`
   - `CORS_ALLOWED_ORIGINS_IN=https://in.trendintel.org`
4. `sudo bash infra/india/make_env.sh https://in.trendintel.org`: writes `apps/*/.env.in` from the US files with `MARKET=IN`, India search
   phrases, Flipkart and creator tracking on, and Firecrawl and the US Best Sellers charts off.
5. Create the database:
   `docker-compose -f docker-compose.aws.yml -f docker-compose.india.yml run --rm migrate-in python -m scripts.create_database trend_intel_in`
6. `infra/deploy.sh` (detached, as in `infra/DEPLOY.md`). It now runs both migrations and waits for both APIs to be healthy.
7. Load the 26 approved YouTube channels:
   `docker-compose -f docker-compose.aws.yml -f docker-compose.india.yml exec api-in python -m scripts.seed_creators scripts/india_youtube_creators.json`
8. In India's Admin (owner, after step 1.4): turn on the switches `flipkart` and, if wanted, creator tracking; check Admin → Monitoring after the
   first nightly runs.

## 3. Notes

- **Shared accounts:** DataForSEO, Apify and the AI providers are the same accounts as the US. Each copy has its own daily budgets (separate Redis
  indexes), but a month's Apify and DataForSEO spend is the sum of both. Firecrawl is off in India until Indian stores are approved, because it shares
  the US credits.
- **Database roles** are server-wide: India's migrations find `app_user` and the others already there and leave them (creation is "if missing").
  Migration 0032 sets role passwords only from variables that the India job gets with the same values as the US job.
- **S3 archive:** India writes to the same bucket and prefixes as the US.
- **Rollback:** remove `apps/*/.env.in` on the server and run `infra/deploy.sh`: only the US copy is started (stop the `-in` containers by hand).
  The database `trend_intel_in` is kept. To undo the resize, set `ec2_instance_type = "t4g.medium"` and `terraform apply`.
- **Later:** AWS Mumbai (Option B in `docs/INDIA_RELEASE_PLAN.md`) when India has paying clients.
