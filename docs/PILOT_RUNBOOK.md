# Pilot Onboarding Runbook

Sprint 10 deliverable (§39/§41: "4-6 week concierge-assisted Pilot with 5-10
design-partner brands"). This is the operator's guide for bringing a design-
partner brand onto the platform, watching it work, and knowing what to do
when something doesn't. It assumes the reader has read `README.md`'s
`## Status` section (what's built, sprint by sprint) — this document is
about *running* the built system, not describing it again.

## 1. Before onboarding the first brand

- [ ] A real deployment target exists (this runbook assumes `docker compose`
  locally today has been replaced by a real environment — see
  [Known Gaps](#4-known-gaps--what-a-real-pilot-still-needs) below;
  `ENVIRONMENT` must **not** be `local` in that environment, since every
  dev-login/dev-admin-signup endpoint 404s outside it on purpose).
- [ ] `ANTHROPIC_API_KEY` is set to a real key. Every LLM-backed step
  (canonicalization, classification, attribute extraction, audience
  inference, explanation generation) silently degrades to a neutral
  fallback without one — the platform still runs, but recommendations lose
  most of their value. Confirm real keys with:
  `docker compose exec api python -c "from app.config import settings; assert settings.anthropic_api_key"`
- [ ] At least one platform_admin identity exists for your team, created
  via the real (non-dev) identity path once Clerk is wired — see
  `apps/api/app/auth/identity.py`'s `verify_clerk_token`. The
  `/auth/dev-admin-signup` bootstrap used throughout this codebase's own
  smoke tests is `environment == "local"`-gated and unavailable outside it.
- [ ] `scoring_rules` has exactly one `active = true` row (BR-018) —
  confirm via `GET /admin/scoring-rules`. The weights it carries are all
  `[ASSUMPTION]`-marked in the source spec (§18-21) — pilot outcome data is
  what actually validates them (§41, "What Must Be Validated Before
  Spending Heavily", item 2). Don't hand-tune them per-brand before the
  first pilot cohort's data exists to justify it.
- [ ] Confirm the ingestion sources you intend to run are what you think
  they are: `GET /admin/sources`. Google Trends and Reddit both have real
  connector code now (post-Sprint-10 ingestion-unstubbing pass — see
  README) but stay `STUB` until the operator makes the actual ToS/
  credential decision: `GOOGLE_TRENDS_CONNECTOR_ENABLED=true` (no account
  needed) and/or `REDDIT_CONNECTOR_ENABLED=true` + a free Reddit app's
  credentials. A pilot brand's trend coverage is only as good as this
  source list; set expectations with the design partner accordingly.
- [ ] Confirm the scheduler is actually running: `docker compose ps` should
  show a `beat` service alongside `worker`. Without it, nothing —
  including the seed list — ingests or scores on its own; every job needs
  a manual `[Retry]` from Admin Monitoring instead.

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
4. **Invite additional team members**: **not currently possible** — no
   Team Management screen/endpoint exists yet (§26 screen 17). Every
   teammate needs their own signup today, which always creates a *new*
   organization, not a seat on the existing one. For a pilot, either have
   only the primary contact use the app, or manually insert additional
   `users` rows (role `client_manager`/`viewer`, same org) the way
   `scripts/client_role_matrix_smoke_test.py` does — a real gap, tracked
   in [Known Gaps](#4-known-gaps--what-a-real-pilot-still-needs).
5. **Alerts** (`/alerts`) — set up at least one rule (e.g. "Opportunity >
   75") so the client doesn't have to remember to check the dashboard.
6. **Reports** (`/reports`) — schedule a weekly digest. Note it's an HTML
   digest, not a PDF (`GeneratedReport.format == "html"` — no PDF renderer
   is wired; see `app/tasks/reports.py`'s docstring), and the email-send
   step honestly fails (no SMTP integration exists) — the report is real
   and viewable in-app either way, but don't tell a design partner to
   expect an email yet.

## 3. What to check when something looks wrong

| Symptom | Where to look |
|---|---|
| No opportunities after onboarding | `GET /admin/jobs` (Admin Monitoring) — has `map_products_to_trends` and `score_opportunities` actually run since the product was added? Both are scheduled jobs (§32: every 2h), not instant; there's no manual "run now" trigger from the client side yet. An admin can retry via `POST /admin/jobs/{job_name}/retry`. |
| A job shows FAILED | `GET /admin/jobs/logs` — the stack-trace excerpt (§27.23's "ERROR panel") is right there. |
| A trend seems duplicated | `GET /admin/trends/review-queue` — dedup_trends queues anything under the auto-merge bar (0.90 similarity + matching category) for human review; check there before assuming it's a bug. |
| A recommendation seems off | Open the Opportunity Detail screen — every recommendation carries evidence links, affected products, lifecycle, confidence, and risks by construction (§22, verified by `scripts/opportunity_smoke_test.py`). If confidence is low, that's the system saying so, not withholding information. |
| Suspected cross-tenant leak | This should be structurally impossible — `scripts/rls_audit.py` and `scripts/cross_tenant_isolation_smoke_test.py` both prove it at the DB and HTTP layers respectively. Run both against the real environment if you ever doubt it; don't just eyeball a screen. |
| A source looks unhealthy | `GET /admin/sources` — `[Retry]`/`[Disable]` are real actions for all four sources now. `STUB` status for Google Trends/Reddit means the operator hasn't set the credential/ToS-acceptance env flag yet — expected, not a bug, until §1's checklist item is done. `DOWN` after that means a real run actually failed (network, rate-limit, credentials). |
| "Who did this?" | `GET /admin/audit-logs` — every admin mutation is recorded immutably (migration `0015_audit_logs`, `app_user` has no UPDATE/DELETE grant on that table — proven, not just documented, in `scripts/admin_smoke_test.py`). |

## 4. Known gaps — what a real pilot still needs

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
- **Team Management** (§26 screen 17) — no invite flow. See §2 step 4
  above.
- **Feedback/outcomes loop** (§40's own "Feedback Loop" acceptance
  criterion, §41's end-to-end workflow's last two steps) — no
  `feedback`/`outcomes` tables or endpoints exist. `historical_accuracy`
  (§21's Confidence input) is permanently the spec's own cold-start
  default (0.5), never actually recalibrated from real outcomes.
  Directly blocks §41's "What Must Be Validated" item 2 (do the scoring
  weights correlate with client-judged relevance?) — there's currently no
  mechanism to capture that judgment at all.
- **Real PDF reports** — HTML only today (§2 step 6 above).
- **Real-time/manual job triggers for clients** — a client still can't
  force a re-score after editing their catalog; they wait for the next
  scheduled cycle (now a real, running schedule — see README's
  ingestion-unstubbing section — or an admin retries the job for them).
- **Google Trends / Reddit** — both have real connector code now (see
  README); still off by default. Turning either on is a real ToS/
  licensing decision outside engineering's control (§41's "What Must Be
  Validated" item 1) — Google Trends needs no account, just accepting
  the risk; Reddit needs a free app registration and a look at current
  API terms. Until at least one is turned on, trend coverage during the
  pilot is limited to the two curated seed-list feeds.
- **Shopify/WooCommerce connector** — written but disabled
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

Track these explicitly per design-partner brand, not just in aggregate —
§41's own point: only real pilot data can validate whether the scoring
weights and the core positioning claim actually hold up.

| Metric | Target | How to measure with what's built |
|---|---|---|
| Precision@Top-10 | `[ASSUMPTION]` ≥70% | Ask the client to judge their top-10 surfaced opportunities (Relevant Trends screen, sorted by Opportunity). No in-app capture mechanism exists yet (see Feedback Loop gap above) — track manually per pilot brand until that's built. |
| Action adoption rate | `[ASSUMPTION]` ≥25% | `GET /admin/audit-logs` filtered to `action IN ('opportunity.act')` — [NOT YET IMPLEMENTED]: opportunity act/dismiss aren't currently written to `audit_logs` (Sprint 10 wired every *admin* mutation, not this client action) — until then, `Opportunity.status = 'acted'` rows, counted per org, is the same information. |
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
