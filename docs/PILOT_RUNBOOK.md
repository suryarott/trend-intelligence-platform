# Pilot Onboarding Runbook

Sprint 10 deliverable (§39/§41: "4-6 week concierge-assisted Pilot with 5-10
design-partner brands"). This is the operator's guide for bringing a design-
partner brand onto the platform, watching it work, and knowing what to do
when something doesn't. It assumes the reader has read `README.md`'s
`## Status` section (what's built, sprint by sprint) — this document is
about *running* the built system, not describing it again.

> **Updated 2026-10-09.** The plan, the budget, the schedule and the success measures for the pilot are in [PILOT_PLAN.md](PILOT_PLAN.md); production could not measure the targets in
> section 5 below (3 validated trends and no opportunity above IGNORE). Sections 1, 2 and 5 are corrected for what the product is now; sections 3 and 6 still hold.

## 1. Before onboarding the first brand

- [ ] A real deployment target exists (this runbook assumes `docker compose`
  locally today has been replaced by a real environment — see
  [Known Gaps](#4-known-gaps--what-a-real-pilot-still-needs) below;
  `ENVIRONMENT` must **not** be `local` in that environment, since every
  dev-login/dev-admin-signup endpoint 404s outside it on purpose).
- [ ] A paid AI model is configured: `LLM_PROVIDER=gemini` with `GEMINI_API_KEY` (Gemini 3.8 Flash), and `OPENROUTER_API_KEY` so OpenRouter answers if Gemini fails (an ordered list of
  two free Nemotron models and a paid one, `app/config.py`). Every LLM-backed step (canonicalization, classification, attribute extraction, audience inference, explanation generation,
  buyer-review labelling) silently degrades to a neutral fallback without one. Check on the server: `docker exec <api container> python -c "from app.config import settings; assert settings.gemini_api_key"`.
  Trend and product `category` also has a local, non-LLM fallback (`app/category_classifier.py`).
- [ ] At least one platform_admin identity exists for your team. Sign-in runs through Clerk on production (`CLERK_ISSUER`, `CLERK_SECRET_KEY`); `ENVIRONMENT` must be `production`, and the
  dev-login and dev-admin-signup endpoints then return 404 (checked on 2026-10-09). The interactive API docs are closed in production.
- [ ] `scoring_rules` has exactly one `active = true` row (BR-018) —
  confirm via `GET /admin/scoring-rules`. The weights it carries are all
  `[ASSUMPTION]`-marked in the source spec (§18-21) — pilot outcome data is
  what actually validates them (§41, "What Must Be Validated Before
  Spending Heavily", item 2). Don't hand-tune them per-brand before the
  first pilot cohort's data exists to justify it.
- [ ] Confirm the data sources are what you think they are: Admin → Sources lists each collector (Google Trends, DataForSEO keywords, the Apify social platforms) and the platform switches
  (the upload analysis, Amazon snapshots, Amazon reviews). The web scraper, Reddit's official API and the Anthropic backend were removed. A brand's trend coverage is only as good as this
  list; set expectations with the design partner accordingly. `GET /admin/ingestion` shows what has actually been staged per source.
- [ ] Confirm the scheduler is actually running: `docker compose ps` should
  show a `beat` service alongside `worker`. Without it, nothing —
  including the seed list — ingests or scores on its own; every job needs
  a manual `[Retry]` from Admin Monitoring instead.
- [ ] Confirm `ingestion-engine` and `ingestion-engine-beat` are also up (`docker ps` on the server) — without them no collector produces anything, whatever the switches say. Admin →
  Monitoring shows each collector's last run and flags one that has not run for too long, and the batch job alerts email the platform admins about failures and missed runs.

## 2. Onboarding one design-partner brand

1. **Signup** (`POST /auth/signup`, or the `/signup` screen) creates the
   organization and a `client_admin` user. This is also when the
   `business_profiles` row is created (empty).
2. **Business Profile** (`/onboarding/profile`) — audience description,
   geography, price position, brand constraints, competitors. Get this
   filled in accurately; `ClientRelevance`'s `audience_overlap` and
   `geography_fit`/`price_position_fit` inputs fall back to neutral
   defaults when it's missing fields, which quietly flattens how
   differentiated the brand's opportunity list looks.
3. **Catalog** (`/catalog/upload` for CSV, or manual entry at `/catalog`) —
   needs ≥1 product with a description for `extract_attributes()` to have
   anything to work with. §40's "Onboarding" acceptance criterion: cold-
   start opportunities should appear on first Dashboard load within
   `[ASSUMPTION] 5 minutes` of completing org+profile+catalog. If nothing
   appears, see [Section 3](#3-what-to-check-when-something-looks-wrong).
4. **Invite additional team members** (built 2026-10-23): the client admin opens **Team**, enters a colleague's
   email and role (Manager can edit, Viewer reads only, Admin can also invite) and sends the invite. The colleague
   signs up through the link and lands in the same organization. The link works once and expires after 14 days; it is
   emailed when email (Resend) is set up, and always shown once to the admin to send by hand. Open invites can be
   revoked from the same page. Since 2026-10-25 the admin can also change a member's role, remove a member (they can no longer
   sign in; what they did stays under their name) and restore them, from the same page. An admin cannot change their own access,
   and the organisation always keeps one admin. Changes apply at the member's next click.
5. **Alerts** (`/alerts`) — set up at least one rule (e.g. "Opportunity >
   75") so the client doesn't have to remember to check the dashboard.
6. **Reports** (`/reports`) — schedule a weekly digest. It is an HTML digest shown in the app and sent by email (Resend) to the organization's users; it has no PDF form.
7. **Prices** (`/pricing`) — open each of the top products and choose "Follow prices" (up to 60 products); the Pricing screen then shows where each price sits against the market,
   re-read weekly, and an alert rule of type "the market for a product I follow changes" tells them when a competitor undercuts them.

## 3. What to check when something looks wrong

| Symptom | Where to look |
|---|---|
| No opportunities after onboarding | `GET /admin/jobs` (Admin Monitoring) — has `map_products_to_trends` and `score_opportunities` actually run since the product was added? Both are scheduled jobs (§32: every 2h), not instant; there's no manual "run now" trigger from the client side yet. An admin can retry via `POST /admin/jobs/{job_name}/retry`. |
| A job shows FAILED | `GET /admin/jobs/logs` — the stack-trace excerpt (§27.23's "ERROR panel") is right there. |
| A trend seems duplicated | `GET /admin/trends/review-queue` — dedup_trends queues anything under the auto-merge bar (0.90 similarity + matching category) for human review; check there before assuming it's a bug. |
| A recommendation seems off | Open the Opportunity Detail screen — every recommendation carries evidence links, affected products, lifecycle, confidence, and risks by construction (§22, verified by `scripts/opportunity_smoke_test.py`). If confidence is low, that's the system saying so, not withholding information. |
| Suspected cross-tenant leak | This should be structurally impossible — `scripts/rls_audit.py` and `scripts/cross_tenant_isolation_smoke_test.py` both prove it at the DB and HTTP layers respectively. Run both against the real environment if you ever doubt it; don't just eyeball a screen. |
| A source looks unhealthy | `GET /admin/sources` — `[Retry]`/`[Disable]` are real actions. (2026-10-25: Reddit and the web scraper were removed in October; the rest of this cell is from before.) `STUB` status for Google Trends/Reddit/web scraping means either the operator hasn't set that source's credential/ToS-acceptance flag in `apps/ingestion-engine/.env` yet, or it has but `app/tasks/staged_ingestion.py` hasn't observed a successful pickup yet — check `GET /admin/ingestion` for what's actually been staged. `DOWN` after that means a real pickup actually failed. |
| "Who did this?" | `GET /admin/audit-logs` — every admin mutation is recorded immutably (migration `0015_audit_logs`, `app_user` has no UPDATE/DELETE grant on that table — proven, not just documented, in `scripts/admin_smoke_test.py`). |

## 4. Known gaps — what a real pilot still needs

> **Superseded 2026-10-04.** The technical gaps are tracked, with evidence and status, in
> [TECHNICAL_GAPS.md](TECHNICAL_GAPS.md). The list below was compiled in an early sprint and is partly out
> of date (for example, Terraform, RDS, TLS and `GET /trends` pagination now exist). Product gaps further
> down are still accurate unless noted.

Compiled from this codebase's own `[NOT YET IMPLEMENTED]`/`[ASSUMPTION]`/
`[SCOPE NOTE]`/`[NEEDS VALIDATION]` tags (Sprint 10's "bug bash" — a
literal grep sweep, not a guess) plus the deployment items no sprint has
touched because there's been nowhere to deploy to yet:

**Deployment / infrastructure (never built — no target has existed):**
- No Terraform/IaC, no managed Postgres/Redis, no load balancer, no TLS
  termination, no secrets vault (Sprint 0's own README note: "the one
  item left unstarted; it only matters once there's somewhere to deploy
  to"). §37's NFR pass this sprint formally **waives** TLS-everywhere,
  managed-vault secrets, pen testing, the 99.5% availability target, and
  daily-backup/point-in-time-recovery — each needs a real deployment
  target to even attempt, let alone measure. See README's Sprint 10
  section for the full NFR compliance table.
- Real Clerk auth is written (`verify_clerk_token`) but never exercised
  end-to-end — no live Clerk application has existed this whole build.
  Every screen in this codebase authenticates via the local dev-identity
  stand-in.

**Product gaps (real scope, not infra):**
- **Team Management** (§26 screen 17) — **built 2026-10-23**: invites by one-time link (migration 0083,
  `app/routers/team.py`, the Team page). See §2 step 4 above. Removing a member and changing a role from the screen were
  built on 2026-10-25.
- **Feedback/outcomes loop — partly built (updated 2026-09-27).**
  - Clients can now rate an opportunity *accurate* or *inaccurate* on its
    detail page. This uses `opportunity_feedback` (migration 0031) and
    `GET`/`POST /opportunities/{id}/feedback`.
  - Once an org has enough ratings, `historical_accuracy` (§21's Confidence
    input) is computed from them. Until then it stays at 0.5.
  - Forecast outcomes accumulate weekly for orgs with 8+ weeks of sales
    (migration 0036).
  - Admin → Pilot Metrics (`/admin/pilot-metrics`) reports Precision@10
    and adoption per org against the pilot targets.
  - Still missing: any use of the outcomes to retune weights. That's Phase
    2 of the forecasting plan, not built.
- **Real PDF reports** — HTML only today (§2 step 6 above).
- **Real-time/manual job triggers for clients** — *partly built since*: uploading a catalogue runs the whole analysis
  at once (the on-upload pipeline), and it can be run again from the product catalogue. The original note: a client still can't
  force a re-score after editing their catalog; they wait for the next
  scheduled cycle (now a real, running schedule — see README's
  ingestion-unstubbing section — or an admin retries the job for them).
- **Google Trends / Reddit / web scraping** — all three have real code
  now, running in the separate `apps/ingestion-engine/` service (see
  README); Google Trends and Reddit still off by default, same reasoning
  as before (ToS/licensing decision outside engineering's control, §41's
  "What Must Be Validated" item 1). Web scraping is on by default but
  pointed only at a scraping-practice site (`books.toscrape.com`) — real
  targets are the operator's own choice, not yet added. Until Google
  Trends/Reddit are turned on and real scrape targets are added, trend
  coverage during the pilot is limited to the two curated seed-list
  feeds plus whatever the default scrape targets produce.
- **Shopify/WooCommerce connector** — *superseded*: the Shopify app connection (OAuth, orders and daily stock sync,
  `app/connectors/shopify_app.py`) is built and its app credentials are on the server (2026-10-25). Whether any client store is
  connected is not checked here. The note below is from the early sprint: written but disabled
  (`shopify_connector_enabled=False`), pending a Partner account +
  API access that hasn't been obtained. Catalog onboarding during the
  pilot is CSV/manual only.
- **Seasonal re-emergence detection** (§15 edge case, `Trend.is_seasonal`)
  — the column exists, nothing sets it yet.
- **`GET /trends` has no pagination** — found by Sprint 10's own NFR load
  test, not guessed: at the full 5,000-trend scale a pilot's trend corpus
  could realistically reach, p95 latency was 1776ms against the 500ms
  budget (see README's Sprint 10 section for the exact numbers).
  `GET /trends/relevant` and `GET /opportunities` — the screens a client
  actually lands on day to day — are both org-scoped and stayed well
  under budget; this only bites the All Trends Explorer screen at real
  scale. Worth fixing before a pilot brand's trend corpus grows large
  enough to notice, not necessarily before pilot kickoff.

## 5. Pilot success metrics (§41)

> **Updated 2026-10-09.** Precision@10 and adoption below need opportunities. Production held 3 validated trends and no opportunity above IGNORE, so they cannot be measured yet; the pilot is
> judged on the measures in [PILOT_PLAN.md](PILOT_PLAN.md) section 5 (first analysis, things each brand did, data coverage, correctness reports, willingness to pay), which Admin → Pilot Metrics now
> shows under "What each client did". Keep tracking the two targets below: they will mean something if the trend corpus grows.

Track these explicitly per design-partner brand, not just in aggregate —
§41's own point: only real pilot data can validate whether the scoring
weights and the core positioning claim actually hold up.

| Metric | Target | How to measure with what's built |
|---|---|---|
| Precision@Top-10 | `[ASSUMPTION]` ≥70% | Ask the client to judge their top-10 surfaced opportunities (Relevant Trends screen, sorted by Opportunity). Clients rate each opportunity accurate/inaccurate in-app; Admin → Pilot Metrics computes Precision@10 over each org's top 10 (last 14 days, ranked by Opportunity). Check the "rated" count before trusting a percentage. |
| Action adoption rate | `[ASSUMPTION]` ≥25% | Admin → Pilot Metrics: acted / surfaced (non-IGNORE) opportunities per org, over the selected window. Opportunity act/dismiss still aren't written to `audit_logs`; the report counts `Opportunity.status = 'acted'` directly. |
| Retention / willingness-to-pay | pilot-to-paid conversion | Business metric, not a system one — track outside the app. |
| Time-to-value | minutes from onboarding completion to first meaningful (non-cold-start) opportunity | `Organization.created_at` → the first `Opportunity.created_at` for that org where `action != 'IGNORE'`. Not currently a built report; a one-off query against `GET /admin/audit-logs`/direct DB access until it's worth a dedicated screen. |

## 6. Bug bash

Run the full regression suite against the target environment before each
new design-partner brand's onboarding, not just once at pilot kickoff —
every prior sprint's exit criteria stays a promise about the *current*
state of the system, not a one-time check:

```bash
docker compose exec api python -m scripts.rls_smoke_test
docker compose exec api python -m scripts.rls_audit
docker compose exec api python -m scripts.auth_smoke_test
docker compose exec api python -m scripts.embedding_smoke_test
docker compose exec api python -m scripts.onboarding_catalog_smoke_test
docker compose exec api python -m scripts.ingestion_detection_smoke_test
docker compose exec api python -m scripts.relevance_smoke_test
docker compose exec api python -m scripts.opportunity_smoke_test
docker compose exec api python -m scripts.alerts_smoke_test
docker compose exec api python -m scripts.admin_smoke_test
docker compose exec api python -m scripts.cross_tenant_isolation_smoke_test
docker compose exec api python -m scripts.client_role_matrix_smoke_test
```

`scripts/nfr_load_test.py` is not part of this routine sweep — it seeds
and then deletes 500 organizations and 5,000 trends, takes several
minutes, and is a capacity check, not a correctness one. Run it after any
change to the scoring formulas, the RLS policies, or the DB schema's
tenant tables — see README's Sprint 10 section for the last measured
numbers.
