# Agentic Ingestion Framework — Architecture & Requirements

Status: proposal (Extraction/QA agents not yet implemented; the Router Agent is, though its fetch options have narrowed — see 2026-09-09 update). Source: `Ingestion engine with Agentic AI Approch.txt` (hybrid scraping strategy note) + the existing `apps/ingestion-engine` service.

**2026-09-09 update**: the anti-detect fetch tier described in the
2026-09-07 update below (Botasaurus) was removed at the user's request,
along with the omkarcloud-hosted amazon.py/tiktok.py connectors (see
`docs/DATA_ACQUISITION_TIERS.md` at the repo root for the full reasoning
and what replaced them). The §3 diagram and phasing item below still
describe Botasaurus/`needs_antibot` as implemented — that's now history,
not current state. What actually happens today: the Router Agent still
detects a bot-walled target (same heuristic), but raises
`UnsupportedTargetError` instead of routing it anywhere — there is no
third fetch tier in this service any more. See
[apps/ingestion-engine/README.md](../apps/ingestion-engine/README.md#bot-walled-targets-no-anti-detect-tier-any-more)
for the current behavior.

**2026-09-07 update** (superseded above, kept for history): two pieces of
this proposal were made real that day:

- The Fetch layer's third tier (§3) — `app/scraping/antibot.py`, using
  [Botasaurus](https://github.com/omkarcloud/botasaurus) (evaluated
  directly from its own source for this project) to drive a real Chrome
  over the DevTools Protocol for targets that need to clear an actual
  bot-detection system, not just render JavaScript.
- The Router Agent (§3) — `app/scraping/router.py`. Rule-based, as
  planned in §5's phasing: a cheap `httpx` probe classifies a target as
  needing plain `httpx`, Playwright (`needs_js`), or Botasaurus
  (`needs_antibot`) automatically, for any target that leaves both flags
  unset. An operator's explicit flag on a target still always wins — see
  [apps/ingestion-engine/README.md](../apps/ingestion-engine/README.md#the-router-agent)
  for the operator-facing details. **Not done**: the robots.txt check
  (FR2) — this router is the classification heuristic (FR1) only, and
  the decision cache is in-process/non-durable pending the Target
  Registry migration (§5 step 1).

Crawl4AI extraction fallback and the QA Agent remain proposed, not built.

## 1. Why this document exists

`apps/ingestion-engine` today is a **fixed-configuration** scraper: every
target is a hand-entered `ScrapeTarget` (`app/config.py`) with a
manually-chosen `parser` name and a manually-set `needs_js` flag, and new
sites get a hand-written parser added to `app/scraping/products.py`'s
`PARSERS` registry before they can be ingested at all.

The source note's premise — free/open-source tools can scrape at scale if
you're willing to run them yourself instead of paying a commercial API per
page — is already how this service is built (`httpx` → `Playwright`
two-tier fetch, `trafilatura` for article text). What it doesn't yet have
is the **agentic** part: something that looks at a new target, decides
*which* free tool and extraction strategy fits it, and only falls back to
a human writing a bespoke parser when it genuinely can't tell. That's the
gap this document proposes closing.

## 2. Source material: the hybrid scraping toolset

| Tool type | Tool | Best for | Why it's $0 |
|---|---|---|---|
| Open-source crawler | **Scrapy** | High-volume static sites (Reddit, forums, news blogs) | Open-source Python framework; scale is bounded only by your own CPU/RAM, not a per-page bill |
| Headless browser | **Playwright** | JS-heavy apps (TikTok trends, Twitter/X, dynamic e-commerce) | Maintained by Microsoft; simulates a real browser, clearing simple anti-bot walls |
| Local no-code scraper | **Web Scraper.io** (Chrome extension) | Quick visual site maps, no code | Runs locally in-browser; no cloud-export page limits |
| Open-source AI scraper | **Crawl4AI** | LLM-ready markdown conversion of arbitrary pages | Fully open-source crawling engine purpose-built to feed AI extraction |

This service already owns two of the four cells (`httpx`/Playwright covers
the crawler + headless-browser rows). The two it's missing are the two
that matter for going "agentic": a bulk static-site crawler (Scrapy) for
volume, and an LLM-ready fallback (Crawl4AI) for sites nobody has written
a parser for yet. Web Scraper.io is inherently a human-in-the-loop,
local-browser tool — it's called out below as an operator utility, not
something the pipeline invokes itself.

## 3. High-level architecture

```mermaid
flowchart TB
    subgraph registry["Target Registry"]
        TR["Target list\n(DB table, replaces the\nSCRAPE_TARGETS_JSON env var)"]
    end

    subgraph router_stage["1. Routing (Agentic)"]
        ROUTER["Router Agent\nclassifies each target:\nstatic vs JS-rendered,\nknown parser vs unknown,\nrobots.txt allowed?"]
    end

    subgraph fetch_stage["2. Fetch"]
        HTTPX["httpx\n(static pages)"]
        SCRAPY["Scrapy\n(bulk static crawls,\nlisting → detail page chains)"]
        PW["Playwright\n(JS-heavy pages)"]
        UNSUPPORTED["Unsupported\n(bot-walled: no anti-detect tier —\nskipped, surfaced as a\nper-target failure)\nBotasaurus removed 2026-09-09"]
    end

    subgraph extract_stage["3. Extraction"]
        KNOWN["Known parser\n(products.py PARSERS:\nJSON-LD / named site parsers)"]
        CRAWL4AI["Crawl4AI\n(HTML → clean markdown)"]
        LLMEXT["Extraction Agent\n(LLM call over the markdown,\nstructured-output schema)"]
    end

    subgraph qa_stage["4. Validation (Agentic)"]
        QA["QA Agent\nschema check, dedup,\nconfidence score,\nquarantine on failure"]
    end

    subgraph out["5. Output"]
        STAGE["staged_raw_signals /\nstaged_products\n(same Postgres tables\nas today, app_ingestion role)"]
        QUAR["quarantine table\n(failed/low-confidence\nextractions, for human review)"]
    end

    subgraph gov["Cross-cutting: Cost & Rate Governor"]
        GOV["politeness delay,\nrobots.txt cache,\nper-domain rate limits,\nLLM token/cost budget"]
    end

    TR --> ROUTER
    ROUTER -->|static, low volume| HTTPX
    ROUTER -->|static, bulk/paginated| SCRAPY
    ROUTER -->|needs_js| PW
    ROUTER -->|bot wall detected| UNSUPPORTED
    HTTPX --> extract_stage
    SCRAPY --> extract_stage
    PW --> extract_stage
    extract_stage -->|target.parser is set\nand known| KNOWN
    extract_stage -->|no known parser| CRAWL4AI
    CRAWL4AI --> LLMEXT
    KNOWN --> QA
    LLMEXT --> QA
    QA -->|pass| STAGE
    QA -->|fail| QUAR
    GOV -.-> ROUTER
    GOV -.-> fetch_stage
    GOV -.-> LLMEXT
```

### Component notes

- **Target Registry** — today's `SCRAPE_TARGETS_JSON` env var doesn't scale
  past a handful of hand-entered targets, and can't record "we tried this
  and it failed" state. Move it to a DB table (`scrape_targets`) with
  columns for `url`, `category`, `known_parser` (nullable), `needs_js`
  (nullable — `NULL` means "let the Router Agent decide"), and
  `last_routing_decision`.

- **Router Agent** — the first agentic component. Given a target URL, it:
  1. Checks `robots.txt` (cached per-domain) and refuses disallowed paths.
  2. Does a cheap `httpx` HEAD/GET probe; if the response looks like an
     empty shell (little text, a `<div id="root">`-style SPA mount point),
     routes to Playwright instead of guessing wrong the way a static
     `needs_js` flag can go stale.
  3. If `known_parser` is set on the target, that always wins — the agent
     never overrides an operator's explicit choice.
  4. Otherwise records the decision so the same target doesn't get
     re-classified (and re-billed, if an LLM call was involved) on every
     run.

- **Extraction Agent (Crawl4AI + LLM)** — only invoked when no named
  parser matches. Crawl4AI converts the fetched HTML to clean markdown
  (same job `trafilatura` does today for plain articles, but structured
  enough to feed a model); the Extraction Agent then makes one LLM call
  with a fixed JSON schema (name/price/category/etc., matching
  `staged_products`' existing shape) so output is a drop-in for the
  current `insert_products`/`insert_raw_signals` calls — no schema change
  needed downstream in `apps/api`.

- **QA Agent** — a cheap, deterministic check (not another LLM call by
  default): required fields present, price parses as a number, dedup
  against `external_id`. Anything that fails goes to a `quarantine` table
  instead of silently dropping (today's failures are just logged and
  skipped — see `run_scrape`'s `failed_targets` list) so a human can look
  at *why* a target failed, not just that it did.

- **Cost & Rate Governor** — cross-cutting, not a pipeline stage. Owns the
  `scrape_request_delay_seconds` politeness delay (already exists),
  per-domain concurrency caps, and — new — an LLM token/cost budget per
  run, since Crawl4AI itself is free but the extraction LLM call is not
  unless self-hosted. This is the guardrail that keeps "agentic" from
  becoming "runs up an API bill against every JS site on the internet."

### What stays exactly as it is

- The two staging tables and the `app_ingestion` role boundary
  ([README.md](../apps/ingestion-engine/README.md)) — this is an internal
  restructuring of *how* rows get produced, not a change to the
  ingestion-engine ↔ apps/api contract.
- Google Trends and Reddit connectors — they're API clients, not scraping
  targets, and are untouched by this proposal.
- The two-tier `httpx`-then-Playwright fetch primitive
  ([fetch.py](../apps/ingestion-engine/app/scraping/fetch.py)) — the
  Router Agent decides *when* to call it with `needs_js=True`, it doesn't
  replace it.

## 4. Requirements

### 4.1 Functional requirements

| ID | Requirement |
|---|---|
| FR1 | The system SHALL classify each scrape target as static or JS-rendered without requiring an operator to hand-set `needs_js`, falling back to the operator's explicit value when one is set. |
| FR2 | The system SHALL check and cache each domain's `robots.txt` before fetching, and SHALL refuse to fetch a disallowed path. |
| FR3 | The system SHALL try a known, named parser (JSON-LD or site-specific) before falling back to LLM-based extraction. |
| FR4 | For targets with no known parser, the system SHALL convert the fetched page to clean markdown (Crawl4AI) and extract structured fields via one LLM call against a fixed schema matching `staged_products`. |
| FR5 | The system SHALL validate every extracted record against required fields and dedup by `external_id` before writing to `staged_raw_signals`/`staged_products`. |
| FR6 | Records that fail validation SHALL be written to a quarantine table with the failure reason, not silently dropped. |
| FR7 | A routing decision (fetch strategy, parser used) for a given target SHALL be cached/persisted so repeat runs don't re-classify (and re-charge, if an LLM call was involved) every time. |
| FR8 | One target's fetch, extraction, or LLM failure SHALL NOT abort the run for any other target (matches the existing per-target isolation in `run_scrape`). |
| FR9 | Bulk static-site crawling (paginated listings, e.g. a forum or blog archive) SHALL be supported via Scrapy for volume the current single-page-at-a-time `httpx` loop isn't built for. |
| FR10 | Every fetch SHALL identify itself with an honest `User-Agent` (as today) and respect a configurable per-domain request delay. |

### 4.2 Non-functional requirements

| ID | Requirement |
|---|---|
| NFR1 | **Cost** — no per-page commercial scraping API. The only recurring marginal cost the framework may introduce is LLM tokens for the extraction fallback (FR4), and that cost SHALL be bounded by an explicit per-run budget (Cost Governor). |
| NFR2 | **Isolation** — this service SHALL continue to hold no tenant-scoped data or credentials `apps/api` doesn't already know about independently, and SHALL continue writing only to the two staging tables via the `app_ingestion` role. |
| NFR3 | **Auditability** — every routing decision and every LLM extraction SHALL be logged with enough detail (target, strategy chosen, model + prompt version used) to explain after the fact why a given row looks the way it does. |
| NFR4 | **Idempotency** — re-running a target SHALL NOT create duplicate `staged_products`/`staged_raw_signals` rows (dedup by `external_id`, as today). |
| NFR5 | **Operator control** — new sources remain off until an operator adds them to the Target Registry; the Router/Extraction agents choose *how* to scrape an approved target, never *whether* to add a new one on their own. |
| NFR6 | **Degradability** — if the LLM extraction path is unavailable (no API key configured, budget exhausted), the system SHALL skip that target (recorded as `skipped_no_llm`) rather than fail the whole run, matching the existing `skipped_disabled` pattern used for Google Trends/Reddit. |
| NFR7 | **Legal/ToS** — `robots.txt` compliance (FR2) is enforced automatically; anything beyond that (a site's own Terms of Service) remains an explicit operator decision per target, exactly as the current README already frames it. |

### 4.3 Explicitly out of scope (for this proposal)

- Web Scraper.io — it's a local, human-driven Chrome extension by design;
  automating it away would defeat its purpose. It stays a manual utility
  an operator can use to prototype a site map before adding a target to
  the registry, not something the pipeline calls.
- Any change to `apps/api`'s side of the hand-off (`staged_ingestion.py`,
  the two staging tables' schema).
- Self-hosting an LLM to drive NFR1's cost further toward zero — worth
  revisiting once real extraction-fallback volume is known, not a
  day-one requirement.

## 5. Suggested phasing

0. ~~**Anti-detect fetch tier.**~~ Was done (Botasaurus, `needs_antibot`)
   as of 2026-09-07; **removed 2026-09-09** at the user's request — see
   the status note at the top of this doc and
   `docs/DATA_ACQUISITION_TIERS.md`. There is no anti-detect fetch tier
   in this service any more; a bot-walled target is skipped, not routed.
1. **Target Registry migration** — move `SCRAPE_TARGETS_JSON` into a DB
   table. Still open. Would also give step 2's decision cache (currently
   in-process, reset on every worker restart) somewhere durable to live.
2. **Router Agent, rule-based — mostly done.** The static/JS-shell +
   bot-wall heuristic (FR1) is live in `app/scraping/router.py`: any
   target left with `needs_js` unset gets classified automatically by a
   cheap `httpx` probe (a detected bot-wall now raises
   `UnsupportedTargetError` rather than routing anywhere, since step 0
   above was removed). **Still missing**: the robots.txt check (FR2) —
   the router doesn't yet refuse a disallowed path before fetching it.
   No LLM involved, as planned.
3. **Crawl4AI + Extraction Agent fallback** (FR3, FR4) — behind a budget
   flag (NFR1, NFR6), for targets with no `known_parser`.
4. **QA Agent + quarantine table** (FR5, FR6) — can land in parallel with
   step 3; today's silent `failed_targets` list is the immediate gap.
5. **Scrapy for bulk static crawls** (FR9) — only once a real target needs
   multi-page pagination the per-target loop can't handle economically.

## 6. Open questions for the operator

- Which LLM (and provider) backs the Extraction Agent, and what's the
  per-run token budget (NFR1)?
- Is a routing/extraction decision cache per-target-per-day acceptable, or
  does content change often enough to need re-classification more often?
- Who reviews the quarantine table, and how often?
