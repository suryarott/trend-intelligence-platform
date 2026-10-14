# Implementation map

**Documentation based inventory, 9 October 2026.** This is a map of what the repository's current documentation says is implemented, partial, disabled, or planned. It is not yet a source-code audit, a deployment check, or a new test run. A state marked “reported working” reflects documented evidence and may still need to be confirmed against the current code and environment.

## How to read the sources

- [`FEATURE_REGISTER.md`](FEATURE_REGISTER.md) is the intended source of truth for feature state. It contains detailed updates through 9 October, but its “Last full review” date remains 27 September; use its row-level dates and evidence carefully.
- [`PILOT_PLAN.md`](PILOT_PLAN.md) records the production readiness snapshot checked 9 October and the remaining pilot gates.
- [`README.md`](../README.md) describes the architecture and development flow, and includes a long implementation history. Its sprint history is not a substitute for the feature register.
- The service READMEs and focused plans below explain architecture and behavior. Plans and probes can describe proposals or older snapshots, not shipped state.
- The three architecture, growth, and pipeline PDFs in `docs/` are dated 6–7 October and are useful snapshots; newer Markdown entries sometimes supersede them.

## Product and service map

| Area | Reported implemented | Partial, disabled, or gated | Reported not implemented / next gate |
|---|---|---|---|
| Web app (`apps/web`) | Next.js client/admin UI; sign-in flows; dashboard, trends, relevant trends, opportunities, catalog, product pages, sales, buy list, forecasts, pricing, research, news, reports, alerts, discovery, onboarding, and admin tools are described across the feature register and web docs. Vitest, ESLint, and TypeScript scripts are configured. | The UI depends on a healthy API and external identity/email configuration. Some rows describe local-working state while the pilot plan records the latest deployed web build. | No documented product analytics for weekly active planners or time-to-first-buy-list. Phone-friendly buy-list/onboarding improvements appear in the growth plan as roadmap work, not confirmed shipped work. |
| API (`apps/api`) | FastAPI routes and workers for authentication, org/profile/catalog, sales import, trend discovery/matching, relevance/opportunity scoring, explanations, alerts, demand forecasts/sensing, competitor pricing, reporting, admin and pilot metrics. PostgreSQL migrations, tenant RLS, versioned scoring rules, API tests and generated OpenAPI spec are documented. | Email delivery has a real path but depends on Resend domain verification. Rule v3.1 is drafted; sales-derived restock behavior remains off until an admin publishes it. Amazon review sentiment is deployed but its source switch is off. | Team invitations are not built. A general client billing/entitlement system is not documented as built. Some quality targets (Precision@10, adoption) cannot yet be meaningfully measured on production pilot data. |
| Ingestion engine (`apps/ingestion-engine`) | A separate Celery service stages signals; documented collectors include Google Trends, DataForSEO keywords, RSS news, Apify social/counters, and Amazon products/reviews. Source controls, query sets, per-run tracking, budget guards and raw archiving are described. | Apify social and Amazon reviews are intentionally off unless enabled in Admin and configured. Google Trends has documented AWS 429 coverage limits. Social “momentum” needs a second reading and longer validation; no verbal momentum label is justified yet. The docs report some production collectors active, but source-by-source status needs a current environment check. | `staged_products` has no consumer. The proposed P1 agentic scraping system (extraction/QA agents and related crawl workflow) is not integrated; the generic scraper was removed. Several sources were deliberately removed or held back for access, relevance, licensing, or policy reasons. |
| Forecasting engine (`apps/forecasting-engine`) | Separate scheduled Celery service with market/search history, keyword universe/cache, category popularity, versioned weekly DemandSignal, seasonal outlook, and forecast outcome snapshots/scoring. It uses an isolated DB role and Redis index. | Search-demand growth work is described as research rather than a live scoring input. Outcome quality depends on accumulating real client history. Sales data is read from the API's tables rather than written by this service. | The pooled ML model / backtesting rollout (phases/sprints 15–17) waits on outcome volume and consent. True per-SKU time-series / launch-curve forecasting is not scoped; launch-curve estimates need launch dates. |
| Infrastructure and operations (`infra`, `.github`) | Docker Compose local stack; Render service definitions; Terraform for AWS networking, RDS, S3, EC2 and alarms; CI for web/API/engines; deploy script, TLS front door, Session Manager, S3 archive, RDS backups and state storage are reported. | The feature register calls AWS test deployment partial. Pilot readiness says 7 alarms are healthy and backups are set, but alarm email delivery awaits subscription confirmation. Restore drill remains a gate. Some code/docs describe deployments as complete while infrastructure remains a test setup. | Production-grade multi-zone resilience, independently reviewed security/privacy material, and some secrets/error-monitoring work remain roadmap or gap items. |

## Functional capability inventory

### Implemented and described as working

- **Identity and tenant boundaries:** Clerk-backed client/admin sign-in, app-issued JWTs, org roles, organization suspension, PostgreSQL row-level security, webhook URL safety, rate limits, CORS, and paginated list responses. The docs cite tenant-isolation tests and a clean-database CI workflow.
- **Catalog and onboarding:** manual/CSV product entry, business profiles, category/product enrichment, sales CSV upload, sales data management, and an upload-triggered analysis pipeline with per-step status/cost. The production pipeline report records one successful run for a fresh test client; the pilot plan still asks for a dry run and realistic product/price checks.
- **Market data and trends:** keyword/search-volume and Google Trends collection, RSS news, signal classification, trend promotion/deduplication, lifecycle, aliases, catalog matching, and trend relevance. Data sources and policy limits are documented in [`DATA_ACQUISITION_TIERS.md`](DATA_ACQUISITION_TIERS.md).
- **Recommendations:** versioned scoring rules, opportunity actions and explanations, feedback/rating storage, manual opportunity exploration, and stale-opportunity cleanup. Rules are immutable when published; v3 is reported live and v3.1 is a draft.
- **Sales forecasting and operations:** 12-week product forecasts when sufficient history exists, early reads for newer products, demand sensing, stockout suggestions, weekly buy lists, quantity overrides, CSV export, and an append-only outcome ledger. These are implemented mechanisms; their usefulness is still unproven on a cohort of real client data.
- **Pricing and research:** Google Shopping competitor comparisons and price-position data; pricing markets are documented for US/UK/India/Germany. Market Research and product-level search/market signals are documented as live.
- **Admin and reporting:** source switches, collector/job monitoring, retry controls, organization/admin operations, scoring simulations, audit logs, pilot metrics/activity, weekly digest, and batch job alerts are described as implemented.

### Built but intentionally off, awaiting configuration, or awaiting a decision

- Apify social sources and Amazon review collection require source switches and credentials/budget. The buyer-sentiment feature was reported deployed 9 October, with the `amazon_reviews` source still off; own-listing sentiment and the client’s ASIN are identified as gaps.
- Shopify order sync exists behind configuration, but the Shopify Partner/app setup is not complete. The pricing plan’s own-price sync and confirmed-listing matching are later phases.
- Rule v3.1 exists as a draft; an admin must publish it before the sales rate / lead-time-aware restock changes take effect.
- Email has a send path, but the sending domain needs verification. AWS alarm email subscription still needs confirmation.
- Multi-market pricing has passed a documented data probe, but the active customer footprint and operational use are described as US-first.
- Social counters can report reach and measured change, but the evidence docs explicitly defer a verbal momentum/virality label until enough readings have been checked against later outcomes.

### Documented as not built, planned, or outside current scope

- Paid subscription billing, plan entitlements/limits, terms, privacy policy, data-processing agreement, and explicit pooled-learning consent workflow are growth-plan work, not reported as implemented.
- Team invites / adding multiple users to an organization are explicitly not built in the pilot plan.
- Product analytics for weekly active planners and time to first buy list are proposed metrics; the growth plan labels them new instrumentation.
- The ingestion agent architecture is a proposal, not a deployed extraction/QA-agent framework. The removed generic web scraper is not part of the active product.
- `staged_products` has no consumer; no documented path turns those staging records into catalog or market products.
- DataForSEO search-growth training is a research pipeline. A pooled model for client demand and a true per-SKU time-series / launch-curve model are gated on sufficient history, consent, or launch-date data.
- Channel-level sales split/cannibalization analysis is partial: channel is stored, but the article gap analysis says nothing uses it.
- The product has no validated pilot evidence yet for its core accuracy/adoption claims. The latest feature-register snapshot cites only three validated trends, no production opportunities above IGNORE, and zero ratings; the pilot itself is not complete.
- Restore testing, alarm notification delivery, the first complete pilot, and some security/operational controls remain open gates.

## Current operating readiness in the docs

The 9 October pilot plan says the production service is on a recent release, migrations 0064/0065 are applied, CI is green, Clerk sign-in works, development login is closed in production, Gemini/OpenRouter respond, v3 is active, backups are seven days, and seven alarms are healthy. It also says the alarm email is still `PendingConfirmation`. The plan calls for closing operator-owned setup items, doing a fresh-signup dry run, raising the Apify usage limit, selecting brands/categories, and checking competitor pricing on a pet product before the cohort starts.

The strongest end-to-end evidence in the docs is the 7 October production upload-analysis report: 15 products, eight analysis steps completed, $0.20 recorded cost, 7m42s elapsed, all seven checks passed. That report also records open issues at the time: momentum not yet validated, a few weak search phrases, some repeat signal cost, timeouts that can under-record spend, and product sentiment not yet implemented at that date. Newer 9 October entries supersede the sentiment status but do not automatically resolve the other issues.

## Documentation conflicts and freshness risks

| Topic | Conflicting documentation | Working interpretation for this map |
|---|---|---|
| Web framework version | Root README calls the web app Next.js 14; `apps/web/README.md` says Next.js 15; `apps/web/package.json` pins Next.js 16.3.8. | Package configuration is the strongest statement of the current code dependency; the README descriptions are stale. Confirm during code/config audit. |
| Competitor pricing phase 2 | `COMPETITOR_PRICING_PLAN.md` §17 says built/tested locally, not deployed; `FEATURE_REGISTER.md` and `PILOT_PLAN.md` say phase 2 was deployed 9 October. `NEXT_MARKETS.md` still says phase 2 is on hold. | Newer production-readiness entries report deployment, but the focused plan and market audit need updating or explicit reconciliation. Verify against the current release and migration state. |
| Buyer sentiment | `SENTIMENT_PLAN.md` says not built; the 8 October probe reports an end-to-end run; 9 October feature-register/pilot entries say deployed, with Amazon collection off. | The plan is stale for implementation status. Treat feature as implemented but disabled and limited; verify exact user-visible behavior and ASIN support. |
| Agentic ingestion | The running ingestion engine is real; older material describes a separate P1 agentic engine as planned/not integrated. The architecture proposal says some router behavior existed in a prior scraper, then that generic scraper was removed. | Distinguish the current scheduled collector service from the proposed agentic scraping workflow. “Ingestion engine exists” does not mean the P1 agentic framework is built. |
| Forecast maturity | The 6 October architecture PDF calls forecasts and scorecard live; the growth plan says there is no proof on real client sales; feature register notes pilot metrics are not yet measurable. | The mechanisms are deployed; predictive quality and customer value are unvalidated. |
| Feature-register review date | Header says last full review 27 September, while rows contain detailed updates through 9 October. | Row-level dates are newer, but the whole register has not been re-reviewed as a coherent snapshot; stale rows may remain. |

## Documentation set reviewed

| Document | What it contributes to the map |
|---|---|
| [`README.md`](../README.md), [`docs/FEATURE_REGISTER.md`](FEATURE_REGISTER.md) | Product structure, local stack, implementation history, current feature-state claims and evidence. |
| [`apps/web/README.md`](../apps/web/README.md), [`apps/web/docs/ARCHITECTURE.md`](../apps/web/docs/ARCHITECTURE.md), [`apps/web/docs/FRONTEND_ARCHITECTURE.md`](../apps/web/docs/FRONTEND_ARCHITECTURE.md) | Web setup, route/product description, system and frontend architecture. Architecture docs use older naming and need comparison to current routes/config. |
| [`apps/api/tests/README.md`](../apps/api/tests/README.md), service READMEs for [`ingestion-engine`](../apps/ingestion-engine/README.md) and [`forecasting-engine`](../apps/forecasting-engine/README.md) | Test environment safety, service boundaries, schedules, database roles and source setup. |
| [`docs/PILOT_PLAN.md`](PILOT_PLAN.md), [`docs/PILOT_RUNBOOK.md`](PILOT_RUNBOOK.md) | Current production readiness, operator tasks, pilot measurements, known limits and client onboarding procedure. |
| [`docs/PIPELINE_TEST_REPORT_2026-10-07.md`](PIPELINE_TEST_REPORT_2026-10-07.md), [`docs/ONBOARDING_PIPELINE.md`](ONBOARDING_PIPELINE.md) | Production upload-analysis evidence, pipeline stages, failures fixed and remaining limits. |
| [`docs/FORECASTING_ENGINE_PLAN.md`](FORECASTING_ENGINE_PLAN.md), [`docs/SEARCH_DEMAND_MODEL_REPORT.md`](SEARCH_DEMAND_MODEL_REPORT.md), [`docs/DATAFORSEO_TRAINING_DATA_PLAN.md`](DATAFORSEO_TRAINING_DATA_PLAN.md), [`docs/OUTCOME_LEDGER.md`](OUTCOME_LEDGER.md) | Forecasting phases, implemented formula and outcome tracking, search-growth research, and data/model gates. |
| [`docs/INGESTION_AGENTIC_ARCHITECTURE.md`](INGESTION_AGENTIC_ARCHITECTURE.md), [`docs/DATA_ACQUISITION_TIERS.md`](DATA_ACQUISITION_TIERS.md), [`docs/DATA_STORAGE_MAP.md`](DATA_STORAGE_MAP.md) | Proposed agentic crawler versus current collector, provider/legal status, and raw-data retention/archive claims. |
| [`docs/APIFY_PROBE_2026-10.md`](APIFY_PROBE_2026-10.md), [`docs/THRESHOLD_EVIDENCE.md`](THRESHOLD_EVIDENCE.md), [`docs/VIRAL_PRODUCTS_PROBE_2026-10-07.md`](VIRAL_PRODUCTS_PROBE_2026-10-07.md) | Source economics and data-quality evidence; explicitly unvalidated interpretations and thresholds. |
| [`docs/COMPETITOR_PRICING_PLAN.md`](COMPETITOR_PRICING_PLAN.md), [`docs/COMPETITOR_PRICING_PHASE0.md`](COMPETITOR_PRICING_PHASE0.md), [`docs/NEXT_MARKETS.md`](NEXT_MARKETS.md) | Pricing phases, market probe evidence and country coverage; contain a deployment-state conflict noted above. |
| [`docs/SENTIMENT_PLAN.md`](SENTIMENT_PLAN.md), [`docs/SENTIMENT_PROBE_2026-10-08.md`](SENTIMENT_PROBE_2026-10-08.md) | Which sentiment sources were rejected or selected, and the Amazon-review implementation evidence; older plan state conflicts with 9 October updates. |
| [`docs/ARTICLE_GAP_ANALYSIS.md`](ARTICLE_GAP_ANALYSIS.md), [`docs/TECHNICAL_GAPS.md`](TECHNICAL_GAPS.md) | Capability gaps versus an external forecasting article, technical debt/security work, accepted risks and operator decisions. |
| [`infra/DEPLOY.md`](../infra/DEPLOY.md), [`infra/terraform/README.md`](../infra/terraform/README.md) | Deployment procedure, checks, AWS resources, backups, restore drill and remaining infrastructure decisions. |
| `docs/Nexsys_Architecture_and_Features.pdf`, `docs/Nexsys_Growth_and_Monetization_Plan.pdf`, `docs/Nexsys_Pipeline_Test_Report.pdf` | Plain-language architecture/features and growth snapshots (6 October), plus production pipeline run evidence (7 October); these predate the newest feature-register entries. |

## Baseline for the next audit

This map deliberately stops at documented claims. The next pass should compare the highest-risk claims to code and runtime evidence in this order: auth/RLS and role checks; spend limits, task retries/timeouts and recorded cost; data-source switches and tenant boundaries; scoring/rule-version behavior; migrations and deployment configuration; client flows for upload, forecast, buy list, pricing and alerts. Then assess code quality by product using the configured scripts and CI policy. Run tests or quality commands only when we start that verification pass.
