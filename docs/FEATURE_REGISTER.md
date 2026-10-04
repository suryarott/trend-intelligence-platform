# Feature register

The single source of truth for what works, what's partial, and what gates
each feature. It replaces status prose scattered across the README, the
sprint notes and the runbook; when those disagree with this file, this file
wins. Update a row in the same change that alters the feature.

**State:**
- **Working**: runs in the local stack, with automated tests or live evidence.
- **Partial**: runs, but a named gap limits trusting it.
- **Built, off**: code exists and is off by default or needs credentials.
- **Planned**: not built.

**Owner:** set per row. The project review asks for three named roles:
- a technical owner for release readiness;
- a product owner for pilot outcomes;
- an analyst for query quality and quarantine review.

Rows marked *unassigned* need one.

Last full review: 2026-09-27.

## Platform

| Feature | State | Evidence | Depends on | Next gate | Owner |
|---|---|---|---|---|---|
| Auth (Clerk sign-in/up → app JWT), client and admin kept separate | Working; separation not deployed (2026-10-04) | `/login` accepts client accounts only, `/admin/login` (Clerk, no sign-up) admin accounts only, each offering "sign out and use a different account"; Sign out now ends the Clerk session (before, an admin could never test as a client); admin sessions are kept out of client pages. Clerk sign-in itself can't be exercised from tests | Clerk keys per environment | Test as a client with a second email after deploy; Clerk production instance before clients | *unassigned* |
| Tenant isolation (RLS, BR-009) | Working | `apps/api/tests/test_tenant_isolation.py` (CI, clean DB) | Migrations 0001+ | Keep green in CI | *unassigned* |
| Pagination, rate limiting, CORS | Working | P0 commit 474a5a7; `X-Total-Count` on list routes | — | — | *unassigned* |
| Email (alerts, reports) via Resend | Partial | Real send path; failures recorded honestly (`alerts_smoke_test`) | Resend domain verification (trendintel.org pending) | Domain verified, one real alert received | *unassigned* |
| Web app (`apps/web`) | Working (local) | Typecheck + lint in CI; production build passes (2026-09-28) | API on HTTPS | Vercel free plan, admin-only, at app.trendintel.org (`infra/terraform/README.md`, "Web app on Vercel"); Vercel Pro before clients log in | *unassigned* |
| Standalone `trend-intelligence-ui` repo | Archived | `ARCHIVED.md` in that repo | — | Archive on GitHub, delete local copy | *unassigned* |

## Ingestion and detection

| Feature | State | Evidence | Depends on | Next gate | Owner |
|---|---|---|---|---|---|
| Apify social collectors (7 platforms) | Built, off | Live run 2026-09-26: 7/8 platforms returned data, cost matched account delta; mock suite in CI. Facebook and Snapchat removed 2026-10-03 (no trend discovery) | `APIFY_*` env + each `apify_*` source **enabled in Admin → Sources** (kill switch) | Pick pilot categories, enable 2–3 platforms, 14 days of pulls under budget | *unassigned* |
| Google Trends / web scraper / DataForSEO keywords | DataForSEO and Google Trends running; scraper off | DataForSEO: 6 signals for $0.09. Google Trends on the server (2026-10-03): Google refuses 3–6 of 6 keywords per run from the AWS address (HTTP 429), 27 signals so far; runs every 6 hours, 15 s apart, and each keyword is keyed by day so refused ones are retried 4×/day. Scraper: needs target sites | Target sites for the scraper | Watch Google Trends coverage for a week; if too thin, DataForSEO's Trends endpoint is ~$0.65/month | *unassigned* |
| Removed sources (2026-10-03) | Removed | Etsy, eBay, Reddit official API, Keyword Planner, Slack, YouTube Data API, Apify Facebook/Snapchat: code deleted, rows dropped by migrations 0043/0044 (`docs/DATA_ACQUISITION_TIERS.md`) | — | — | — |
| Evidence contract (URL, published_at, query, metrics, run id) | Working | Migration 0037; `test_staged_evidence_reaches_raw_signals`; trend page links out | — | Use evidence in explanations/reports | *unassigned* |
| Versioned query sets | Working (generic only) | `app/query_sets.py`, `tests/test_query_sets.py` | Pilot category decision | Review sets with design partners, set `INGESTION_QUERY_CATEGORIES` | *unassigned* (analyst) |
| Producer-side kill switch | Working | `tests/test_db.py`, Apify platform filter test | Migration 0037 grant | — | *unassigned* |
| Collector runs in Admin → Monitoring | Working (deployed 2026-10-03) | Migrations 0042/0043 applied on RDS; live `collect_google_trends` rows appear (ok and failed, with the refused keywords as the error); database test proves the INSERT-only login can write them | — | Watch the Jobs Failing card | *unassigned* |
| Trend detection + BR-001 source families | Working | `test_same_platform_via_two_connectors_does_not_confirm_itself` | Embeddings, LLM (optional) | Tune thresholds on real pilot data | *unassigned* |
| Lifecycle stages | Working | `apps/api/tests/test_lifecycle.py` (full days, publish-time, families) | Signal volume | Validate stages against analyst judgment on 20 trends | *unassigned* |
| `staged_products` → catalog/market products | Planned | No consumer exists | Pilot needing competitor prices | Build only if a pilot category needs it | *unassigned* |
| P1 agentic ingestion engine (separate repo) | Planned (decision) | Not integrated | Decision: port pieces or park | Owner decision | *unassigned* |

## Scoring and forecasting

| Feature | State | Evidence | Depends on | Next gate | Owner |
|---|---|---|---|---|---|
| Relevance / opportunity scoring, rules versioning | Working; v3 live, v3.1 draft ready (2026-10-04) | Smoke tests (`relevance_`, `opportunity_`); `apps/api/tests/test_scoring_calibration.py`. v3.1 (migration 0045) = v3 + a `calibration` group (source count 3, recency window 21 days, velocity ref 5, persistence 90 days), inactive until an admin runs Simulate and Publishes. Live server has 47 signals, 3 trends, **0 products**, so no opportunity can exist yet | Trends + a client catalog | Client uploads products; admin Simulates and publishes v3.1; Precision@10 ≥ 70% in pilot | *unassigned* |
| Opportunity feedback → historical_accuracy | Working | Migration 0031; ratings in UI | Client ratings | Enough ratings per pilot org to trust the ratio | *unassigned* (product) |
| Pilot metrics (Precision@10, adoption) | Working | `/admin/pilot-metrics` + Admin → Pilot Metrics; `apps/api/tests/test_pilot_metrics.py`; migration 0038 | Client ratings and acted/dismissed actions | Review weekly during the pilot | *unassigned* (product) |
| DemandSignal formula (weekly) | Working | `demand_signal_smoke_test`, snapshots test | DataForSEO (optional) | — | *unassigned* |
| Forecast outcomes history | Working (since 2026-09-27) | `apps/forecasting-engine/tests/test_forecast_outcomes.py` | 8+ weeks sales per org | First real outcomes two weeks after an org qualifies | *unassigned* |
| Search-demand growth model (keyword history from DataForSEO API) | Planned | `docs/DATAFORSEO_TRAINING_DATA_PLAN.md`; live probe 2026-09-28: 94 months/keyword at ~$0.00014/keyword | DataForSEO credentials; spend cap approval; raw archive (history is stored in S3, not RDS) | Scope + cap decision, then steps 1–3 (~$4 pilot / ~$20 all categories) | *unassigned* |
| Readiness/backtesting, pooled model (Sprints 15–17) | Planned | — | Outcome history, BR-010 consent decision | Written consent policy before pooled training | *unassigned* |
| Shopify orders sync (per client) | Built, off | Migration 0040; OAuth + expiring tokens + GraphQL; `tests/test_shopify_app.py` (mocked Shopify) | Our Shopify app in the Dev Dashboard + `SHOPIFY_APP_*`, `INTEGRATION_ENCRYPTION_KEY` | Create the app, connect one real store, confirm first sync; request `read_all_orders` | *unassigned* |
| Sales CSV upload + Sales Data screen | Working | `/sales`; re-uploads replace days (no double counting); `tests/test_catalog_and_sales.py` | — | First client with 8 weeks of history | *unassigned* |
| Onboarding (profile + products) | Working | 5-step wizard writes organization and business profile; product import step; browser-verified | — | — | *unassigned* |
| Catalogue onboarding (9 fields) and cards | Working locally; not deployed (2026-10-04) | Upload and manual add take SKU, Product Name, Category, Description, Price, Current Stock, Avg Wkly Sell-Through, Lead Time and MOQ (headers matched ignoring case/spacing; `$22.00`, `1,200`, `21 days`/`3 weeks` read); migration 0046 adds `products.price`; prices on cards and list; the exact 10-product sheet verified end to end (10/10 rows, all numbers stored); `tests/test_catalog_and_sales.py` | Redeploy (migration 0046) | Client uploads the real catalogue | *unassigned* |
| Product enrichment (Google Shopping via DataForSEO Merchant API) | Working | Migration 0041; search → client confirms listing → specs, images, prices across sellers; `tests/test_dataforseo_merchant.py`; live run 2026-09-27 ($0.004 per product) | DataForSEO credentials | Review listing image usage rights before showing photos outside the client's own workspace | *unassigned* |
| Pet Supplies category | Working locally; not deployed (2026-10-04) | Added to the category list, offline classifier, market keywords, collector search terms and category icons; "Pet Supplies", "Pets" and "Home & Kitchen" labels now map directly (no AI guess) | Redeploy | Set `INGESTION_QUERY_CATEGORIES=home,tech_accessories,pet_supplies` on the server so collectors search this client's categories | *unassigned* |
| Lead-time-aware restock quantity | Built; off until rule v3.1 is published (2026-10-04) | Quantity = sales over (lead time + 8-week cover) + safety − stock, rounded up to MOQ, so an order still covers what sells before it arrives (before: lead time only set the CRITICAL/WARNING label). Flag `purchase_recommendation.lead_time_aware` on the v3.1 draft (migration 0047); v3 keeps the old maths (BR-018). `apps/api/tests/test_purchase_recommendation.py` | Deploy, then Admin → Scoring Rules → v3.1 → Simulate → Publish (this also switches on the calibration knobs) | Check a real SKU's quantity after publishing | *unassigned* |
| Market Research screen (Google Trends via DataForSEO) | Working locally; not deployed (2026-10-04) | `/research`: interest over time (compare up to 5 keywords), seasonality, strongest regions, related searches and topics (single keyword only, a DataForSEO limit); 7 countries; link from each product. $0.011 per report (live), same search by the same org read back free for 24h, 20 new reports/org/day (`research_reports`, migration 0048). Verified live in the browser; `apps/api/tests/test_research.py`. Not built: hourly data, trending searches, realtime, top charts (not reliable or not product-relevant) | Deploy (migration 0048); DataForSEO credentials (already on the server) | Confirm the real-latency feel on the server (a fresh report took 36s locally) | *unassigned* |
| Multiple industries + market ideas (adjacent products) | Working locally; not deployed (2026-10-04) | Onboarding takes several industries (8: added Fitness & Gym, Pet Supplies); `organizations.industries` (migration 0049). Each industry adds ~10 curated product ideas (`app/market_ideas.py`) as hidden `watchlist` products (`app/market_watchlist.py`), so a gym client with no catalogue still sees creatine/protein trends. Before this, industry was only a label and trends were scored only against products already in the catalogue. Ideas use a stricter match threshold (0.58, `MARKET_IDEA_MAPPING_THRESHOLD`; at 0.45 sandals matched lifting straps). Shown as "market idea, not in your catalogue" on opportunity and trend pages; kept out of the product list, counts, coverage and the forecasting engine. Verified on the dev DB with real embeddings; `tests/test_market_watchlist.py` | Deploy (migration 0049); collectors must search the same categories (`INGESTION_QUERY_CATEGORIES` includes `fitness_wellness` etc.) | Existing orgs get ideas when they next save onboarding; un-picking an industry leaves its old opportunities until a cleanup is built; idea lists are hand-written starting points | *unassigned* |
| Market-trend score from Google Trends (per product) | Built locally; not deployed; scoring use is off until v3.1 is published (2026-10-04) | Weekly job in the forecasting engine (`app/jobs/market_trend_refresh.py`, Mondays 01:00 UTC): each client's own products first, then industry market ideas, capped at 50 per client, keywords shared across clients. Source: DataForSEO Google Trends ($0.011/call, `MARKET_TREND_DAILY_DATAFORSEO_CALLS`=300 ceiling) with pytrends as the free fallback (`MARKET_TREND_PROVIDERS` sets the order). Score 0-100 (50 = flat) from 4-week and 12-week momentum and change vs the same weeks last year (`app/market_trend.py`, weights are an [ASSUMPTION] to calibrate). Stored in `keyword_market_trends` (migration 0050, global, no RLS). Products are looked up by an AI-extracted short search phrase (`attributes.search_query`), not their long names. Used by the API only under rule v3.1: opportunity score x(1 +- 0.2), restock uplift x(0.8-1.5, never below the baseline); a fresh reading replaces the keyword-volume blend so search growth isn't counted twice. Product page shows a Market Trend card. `apps/forecasting-engine/tests/test_market_trend.py`, `apps/api/tests/test_market_trend_scoring.py` | Deploy (migration 0050 + the forecasting image gets pandas/pytrends); publish v3.1 in Admin; DataForSEO credentials (already on the server) | Check real readings for the first client catalogue; calibrate the weights | *unassigned* |
| Manual opportunity search | Working | `GET /opportunities/explore`; `tests/test_explore.py` | Detected trends only | Add unmatched searches to query sets | *unassigned* |

## Operations

| Feature | State | Evidence | Depends on | Next gate | Owner |
|---|---|---|---|---|---|
| CI (web + api + both engines, clean Postgres) | Working | `.github/workflows/ci.yml` | — | Require green CI on `main` (branch protection) | *unassigned* |
| AWS test deployment (EC2 + RDS) | Partial | Running api/worker/beat; plan shows only safe changes | Terraform (local state) | Apply hardening; move state to S3 | *unassigned* |
| TLS | Working (2026-10-03) | https://api.trendintel.org (Let's Encrypt, auto-renew); API container bound to 127.0.0.1; CORS allows only https://app.trendintel.org; port 8000 closed in the firewall | — | — | *unassigned* |
| RDS deletion protection + final snapshot | Working (applied 2026-09-29) | `terraform apply`; deletion_protection=true, final snapshot on | — | Run the restore drill (`infra/terraform/README.md`) | *unassigned* |
| Session Manager (shell access without SSH) | Working (2026-10-03) | Server `Online` after one reboot; commands run through `aws ssm send-command`. SSH (22), port 8000 and the database bootstrap rule are closed (`terraform plan` clean; inbound is only 80/443, database only from the VPC) | Console region **us-east-2** (Ohio) | — | *unassigned* |
| Ingestion/forecasting engines on AWS | Deployed, partly collecting (2026-10-03) | Schedules fire on time, no errors (logs). `dataforseo_keywords`: DataForSEO login added to the collector, manual run inserted 6 signals for $0.09. `google_trends`: enabled in Admin, server switch off. web scraper, all Apify platforms: off in Admin | Apify platforms chosen (none enabled); Google Trends coverage watched for a week | A week of daily runs; first weekly forecasting run Mon 5 Oct 01:30 UTC | *unassigned* |
| Raw data archive (S3) | Working (2026-10-03) | First real objects landed: `api/dataforseo_keywords/…` (raw response) and `staged-signals/dataforseo_keywords/…` (the 6 staged rows) after a manual run | — | Check objects keep arriving daily | *unassigned* |
| Terraform state in S3 | Working (2026-09-29) | State migrated to `nexsys-pilot-tfstate-875699231251` (versioned, S3 native lock); plan from it shows only the pending resize | — | Delete the local `terraform.tfstate*` backups after the next successful apply | *unassigned* |
| RDS raw-signal retention (90 days) | Planned (decision) | S3 now holds the full record | Rule for signals of live trends (scoring reads all of them) | Decide before January 2027, when the first signals turn 90 days old | *unassigned* |
| Pilot (1–2 categories, small cohort, 14 days) | Planned | Measurement ready (Pilot Metrics) | Categories, partners, Apify budget | Precision@10 ≥ 70%, adoption ≥ 25% on Admin → Pilot Metrics | *unassigned* (product) |
