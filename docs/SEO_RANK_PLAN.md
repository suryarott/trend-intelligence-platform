# Search ranking plan: Amazon page 1, then Google SEO

Written 2026-12-09. A plan only: nothing here is built yet. The owner asked for "SEO rank tracking", then added "or Amazon search SEO, so
their products show on the first page". These are two features. Both reuse the rank tracker (`app/rank_tracking.py`, migrations
0096–0099), the listing gaps (`app/listing_keywords.py`), rank events and alert delivery.

**Recommendation: build A (Amazon page 1) first, then B (Google SEO).**
- **A costs nothing to run.** Every number it needs is already in `amazon_listing_snapshots`, about 54 listings per client phrase each week.
- **A fits our clients.** They are marketplace sellers (Amazon, Flipkart). A page-1 place drives their sales more directly than their own website does.
- **B needs a new paid collector and a client website.** No organisation stores a website today.

---

## 1. What exists today

| Piece | Where | What it does | Live (2026-12-08) |
|---|---|---|---|
| Rank tracker | `app/rank_tracking.py`, `/rank-tracker` page | Organic Amazon rank of the client's ASIN per phrase; change over about a week; top 10 / top 50; history | 2 tracked phrases US, 0 IN; 0 rank events |
| Flipkart rank | `app/flipkart.py` | The same for Flipkart (India), by FSN | Partial |
| Listing gaps | `app/listing_keywords.py`, `GET /keywords/…gaps` | Search words the top listings' titles use that the client's title lacks | Built |
| Rank events and alerts | `app/tasks/rank_events.py`, alert rule `{"metric": "rank_event"}` | moved_up/down, entered/left top 10, dropped out, found; email, Slack, webhook | Built; Slack added in #90 |
| Amazon search data | `amazon_listing_snapshots` | Per phrase and day: `organic_rank`, title, price, rating, reviews, bought past month, best seller, Amazon's choice, offers, image | About weekly per client phrase (DataForSEO Merchant, about $0.003 a search) |

**What's missing for "get me on page 1":** the tracker says *where* a product ranks, and the gaps cover title words only. Nothing tells a
client *why* page 1 beats them, or *what to change*, or whether a change worked.

---

## A. Amazon page 1 ("Page-1 gap")

### A1. The goal
For each catalogue product and phrase where the product is **not in the organic top 16** ([ASSUMPTION] Amazon's desktop page 1 holds about 16–22 organic results; `PAGE1_ORGANIC`, checked against the snapshots in the first build), show:
1. how it compares with the page-1 listings;
2. a short list of changes, most effective first;
3. after the client edits the listing, whether the rank moved.

### A2. Benchmark against page 1 (pure functions, free)
Compare the client's listing with the organic page-1 listings of the same reading, using the **median** and the **share** of page-1
listings that meet each point:

| Signal | Source column | Shown as | Example action |
|---|---|---|---|
| Phrase words in title | `title` (existing `keyword_gaps`) | Words 7 of 10 page-1 titles have and yours lacks | "Add 'stainless steel' to the title" |
| Price | `price` | Yours vs page-1 median and range | "You are 38% above the page-1 median" |
| Rating | `rating` | Yours vs median; share at ≥4.3 | "Page 1 is 4.4+; yours 3.9: fix the top complaint" (link to review sentiment, P8) |
| Reviews | `reviews` | Yours vs the 25th percentile of page 1 | "Page 1's smallest listings have 300 reviews; you have 40" |
| Sales velocity | `bought_past_month` | Yours vs median (Amazon's rounded figure) | Context only: no direct action |
| Badges | `best_seller`, `amazon_choice` | Count on page 1 | Context |
| Offers | `special_offers` | Share of page 1 with a coupon or deal | "6 of 16 run a coupon" |
| Ad pressure | `amazon_sponsored_snapshots` | Sponsored slots on page 1 | "8 ads above the fold: page 1 here needs ads, not only SEO" |
| Our own listing found? | `organic_rank` | Rank, or "not in the top 50" | — |

A **page-1 readiness score** (0–100) is a weighted count of the points met. The weights are a proposal: the title is 40% (the one input the client fully controls, and the one the listing gaps already measure), and rating, reviews and price are 20% each. The score is shown with its parts, never alone. Later it
is checked against what actually moved (A5).

**Honesty rules:**
- "Amazon's ranking is not public. These are the traits the listings on page 1 share."
- An action is never shown when page 1 itself is mixed, for example a price spread wider than 3×.
- Flipkart (India) gets the same treatment from `marketplace_listing_snapshots` (title, price, rating, reviews), but without the sales or badge columns.

### A3. "Did my change work?"
- **Record a listing change:** a client marks "I changed this listing" with a date and a note (title, price, images, coupon). Shopify
  title changes would be picked up on their own later, where connected (0 connections today).
- **Show the result:** the history chart draws a line on that date, and after 2 readings it says how the rank moved.
- **Feeds the outcome ledger (P26).** This is the proof clients and we need: "after the title change, rank 34 → 12 in 2 weeks".

### A4. Data model (migration 0114)
- `listing_changes`: organization_id, product_id, changed_on, what (`title`|`price`|`images`|`coupon`|`other`), note, created_by. Tenant-scoped (RLS).
- No new snapshot table: the benchmark reads existing rows.
- Rank events gain nothing. The existing kinds already cover "entered the top 10", and a new kind `entered_page1` is added.

### A5. API and screens
- `GET /rank-tracker/{product_id}/page1?phrase=…`: the benchmark rows, the actions and the readiness score.
- `POST /rank-tracker/{product_id}/changes` (editors).
- **Rank tracker page:** a "Why not page 1?" drawer on each row, and a "Page 1" column on Amazon (and Flipkart in India) with ✓, or the gap count.
- **Alert rule option:** "my product reached page 1", which is `rank_event` with kind `entered_page1`.

### A6. Cost
- **$0 extra:** it reads data the platform already buys.
- **More phrases cost money:** each phrase a client tracks beyond their own products costs about $0.003 per reading through the
  existing `rank_tracker_new_phrases` switch (now OFF). Turning it on for paying plans is a separate decision.

### A7. Effort
- **Backend:** about 2 days (benchmark functions and tests, `listing_changes`, endpoints, the new event kind).
- **Web:** about 2 days (drawer, column, change marker on the chart).

---

## B. Google SEO rank tracking

### B1. The goal
Where the client's **website** ranks in Google's organic results for its phrases, in its market (google.com in the US, google.co.in in
India). It sits next to its Amazon and Flipkart ranks, with history, changes and alerts, plus which domains hold the top 10.

### B2. Data source: DataForSEO SERP API (licensed; we never scrape Google ourselves)
- **Call:** `POST /v3/serp/google/organic/task_post` on the standard queue, then `task_get/advanced/{id}` (the full page; the 2026-12-09 probe showed the regular format has no page blocks). This is the same task pattern as
  `connectors/amazon_products.py`, with the same login and the raw archive to S3. `location_code` and `language_code` are taken from `MARKET`.
- **Price** ([DataForSEO pricing](https://dataforseo.com/pricing/google-serp/google-organic-serp-api), read 2026-12-09): $0.0006 per 10
  results on the standard queue. Extra depth bills per 10 more results, so **depth 30 ≈ $0.0018** and **depth 100 ≈ $0.006** per phrase.
  Another DataForSEO page says depth is billed per 100 instead, so **phase 0 confirms the real charge with a probe**.
- **Allowlist:** since 2026-12-09 the account allows the platform server, and keyword volumes ran ok.

### B3. Data model (proposed, a later migration)
- `organizations.website_domain`: the client's site, e.g. `example.com`. Entered in Settings and onboarding; optional, and B is hidden when
  it is empty. A Shopify connection's `shop_domain` is `*.myshopify.com`, not the public domain, so it is only a hint.
- `google_serp_snapshots`: platform-wide, like `amazon_listing_snapshots`, so a phrase two clients share is read once.
  - Columns: phrase, market, captured_on, depth.
  - `results` (JSONB): top N `{rank_group, rank_absolute, domain, url, title}`.
  - `features`: flags for an AI overview, a shopping pack, or a People-also-ask box above the results.
- **Privacy:** as with Amazon tracked phrases, a client sees only readings dated after it started tracking a phrase.
- `rank_events.surface`: `amazon` | `flipkart` | `google`, default `amazon`. The unique key gains `surface`.

### B4. Matching and computation (pure functions)
- **Matching:** the client's best organic place is the lowest `rank_group` whose domain is the client's domain or a subdomain of it, with
  `www.` ignored. Matching uses the registrable domain, so `shop.example.com` counts and `example.com.evil.net` does not.
- **When the site isn't found:** "not in the top N", never rank 0. This follows the rank tracker's existing rule.
- **Page position:** `rank_absolute` is shown as well, because AI overviews and shopping packs push organic result 1 down the page.
- **Reuse:** change and events reuse `rank_tracking.event_kinds`.

### B5. Jobs
- **Collector:** `collect_google_ranks` in the ingestion engine runs **weekly** (`google_rank_refresh_days = 7`).
  - **Phrases:** the client's own product phrases plus its tracked phrases, for organisations with a `website_domain`.
  - **Limits:** at most `google_rank_max_phrases_per_run`, plus a daily Redis budget `google_rank_daily_budget`, like the Amazon rank phrases.
  - **Admin switch:** `google_rank_tracker`, seeded **OFF** because it is paid.
- **Alert schedule:** added to `batch_schedule.py` with `silent_when_off=True`.
- **Events:** `evaluate_rank_events` also reads the Google surface.

### B6. Screens
- **Rank tracker:** a **Google** column next to Amazon and Flipkart, and a Google line in the phrase history.
- **"Who ranks" drawer:** the top 10 domains and URLs for the phrase, the client's own result highlighted, and the page features above it.
- **Settings:** a "Your website" field with a "Check" button that runs one reading now. It is limited per hour, because each reading is paid.
- **Alert rules:** the rank-change rule gains "on: Amazon / Flipkart / Google".

### B7. Cost per client
| Client size | Phrases | Depth 30, weekly | Depth 100, weekly |
|---|---|---|---|
| Small | 15 | about $0.12/month | about $0.39/month |
| Typical | 50 | about $0.39/month | about $1.30/month |
| Large | 200 | about $1.55/month | about $5.20/month |

Shared phrases are read once per market, so the real cost is lower. Proposal: depth 30, which covers pages 1–3. Depth 100 only for plans that pay for it.

### B8. Effort
- **Phase 0 probe:** half a day, under $0.10. 20 phrases per market at depth 10, 30 and 100; record the charge, the turnaround, domain-match
  quality on 3 real client sites, and how often an AI overview appears.
- **Backend:** about 3 days (connector, snapshots, matching, the `surface` on events, settings field, tests).
- **Web:** about 2 days.

---

## 4. Risks
| Risk | Handling |
|---|---|
| Google results vary by location, device and person | One location per market (the country), desktop. The screen says "a sample from <country>, desktop", never "your rank" |
| AI overviews and shopping packs push organic results down the page | Show `rank_absolute` and the page features next to the organic rank |
| The billing of DataForSEO depth is unclear (2 pages disagree) | Phase 0 probe; the daily budget caps the spend either way |
| Amazon's ranking is secret, so a page-1 score can mislead | Show the parts, word it as "page 1 shares these traits", and check it against real moves (A3) before giving it any weight |
| Client sells on a marketplace only, with no website | B stays hidden; A covers them |
| Clients track many phrases | Plan limits on tracked phrases, plus switches and budgets |

## 5. Decisions for the owner
1. **Order:** A first, then B (recommended), B first, or both at once.
2. **Google depth:** 30 (pages 1–3, recommended) or 100.
3. **Cadence:** weekly (recommended) or daily for higher plans. Daily costs 7×.
4. **Plans:** which plans include Google tracking, and how many tracked phrases each gets. The switch stays OFF until decided.
5. **Competitor domains:** let a client name up to 3 competitor sites and track them too. This costs nothing extra (same readings): phase 2 of B?
6. **Flipkart page-1 gap in India:** in A's first release, or after?

## 6. What I would not build
- **Scraping Google directly:** against Google's terms, and it gets blocked. DataForSEO is licensed and cheap.
- **Local results (maps pack) and mobile-vs-desktop splits:** not what product sellers need yet.
- **Automatic listing edits on Amazon:** the client changes the listing. We show what to change and whether it worked.
- **A promise of page 1:** the screen never says "do this and you will rank".

## 7. Part A as built (2026-12-09, not deployed)
- **Backend:**
  - `app/page1.py` holds `benchmark()` (pure) and `report()`, which reads the newest saved search.
  - **The four scored checks:** title words, price, rating and reviews, weighted 40/20/20/20.
  - **Context only:** sales, badges, deals and ads.
  - **Title advice:** each missing word is named once.
- **Endpoints:**
  - `GET /rank-tracker/page1`: for phrases the client owns or tracks, and for a tracked phrase only from reads after it started tracking it.
  - `GET`, `POST` and `DELETE /rank-tracker/changes`: posting and deleting are for editors; dates must be within the last year and not in the future.
- **Migration 0114:**
  - adds the `listing_changes` table, with row-level security;
  - adds the rank event kind `entered_page1`, raised for a move onto places 11–16 from below 16. A jump straight into the top 10 stays `entered_top10`.
- **Alerts:** the existing "My Amazon ranks move" rule sends every event kind, so a page-1 event goes out with no new rule option.
- **Web:**
  - The Rank tracker marks a "page 1" badge on places 1–16, and a not-on-page-1 row's button reads "Why not page 1?".
  - The panel shows the checks, the actions, the context and the caveat. It has a "Mark change" form.
  - Each change shows how the rank moved after it, once there are 2 reads, and appears as an amber line on the history chart.
- **Not in this release:**
  - a Flipkart (India) page-1 comparison (decision 6);
  - automatic detection of title changes from Shopify;
  - checking the score's weights against real moves. That needs some marked changes first.

## 8. Part B as built (2026-12-09, not deployed)
- **Defaults used** (the plan's recommendations, since decisions 2–5 were not answered separately):
  - Google pages 1–3 (depth 30), read weekly;
  - the Admin switch `google_rank_tracker` seeded **OFF**;
  - no competitor domains yet;
  - every plan that has the rank tracker gets the Google column.
- **Ingestion engine:**
  - `connectors/google_serp.py` uses the DataForSEO SERP API on the standard queue (priority 1), in the market's country, desktop. It polls for up to 10 minutes; a phrase still queued is read again the next day.
  - The task `run_google_ranks` runs daily at 06:00 UTC and reads only phrases whose last read is 7 days old.
  - **Limits:** 200 phrases a run and 300 a day (Redis key `dataforseo_google_rank`). Each run records its real cost.
- **Migration 0115:**
  - `organizations.website_domain`;
  - the `collector_google_phrases` table (phrase only);
  - the `google_serp_snapshots` table (platform-wide, no row-level security);
  - `rank_events.surface` (`amazon` | `google`), now part of the unique key;
  - the switch, seeded OFF.
- **API:**
  - `app/google_ranks.py` handles domain matching (a subdomain counts, a lookalike does not), the place, the page position and the week's change.
  - **Privacy:** the same rules as the Amazon tracker.
  - **Tracker and export:** each phrase gets `google`, and the CSV export gets a Google row.
  - **Who ranks:** `GET /rank-tracker/google` returns Google's page 1 with the client's site marked.
  - **Website setting:** set by a client admin through `PATCH /organizations/me` with `website_domain`. A link is cut to its domain, and a blank value clears it.
  - **Publishing:** `publish_google_phrases` publishes the own and tracked phrases of website clients only, round-robin across clients, at most 500.
- **Events:**
  - The same rules as Amazon. Google's page 1 is its top 10, so there is no `entered_page1`.
  - There is one Google event per phrase even when several products share it.
  - The headline names the website ("example.com moved up 9 places under … on Google").
  - The existing rank alert rule sends them.
- **Web:**
  - A "Your website" line on the Rank tracker.
  - A Google column with the place, the move and the place on the page.
  - "Who ranks on Google" in each row: page 1, the client's site marked, and what else is on the page (AI overview, People also ask …).
- **Before switching on:**
  - Run the phase 0 probe: about 20 phrases at depth 10/30/100, about $0.10, to confirm the real charge and the turnaround.
  - Then turn on `google_rank_tracker` in Admin → Sources.

## 9. Phase 0 probe (2026-12-09, US)
- **What ran:** 10 client phrases × depth 10/30/100, standard queue, desktop, United States. 30 searches, about $0.07.
- **Charges:** depth 10 cost $0.0006 and depth 30 cost **$0.0018**, matching the plan. Depth 100 cost $0.0042–$0.006: DataForSEO charges per 10 results actually returned (about 76 organic came back).
- **Turnaround:** about 2½ minutes on the standard queue.
- **Where organic result 1 sat:** places 2–5 on the page, below ads.
- **Fix:** the regular results format has no page blocks (AI overview, People also ask …), so the connector now reads `task_get/advanced`. The charge is made when the search is posted, so the format does not change it.
