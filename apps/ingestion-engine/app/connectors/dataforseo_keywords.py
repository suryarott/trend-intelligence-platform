"""DataForSEO Keyword Data source adapter — `keywords_data/google_ads/
search_volume/live`, a paid reseller of the same underlying data
`keyword_planner.py` wants (search volume, CPC, `monthly_searches`
history) via Google's own Google Ads API. Confirmed directly against
DataForSEO's docs before building this: "We use Google Ads API as a
data source" — DataForSEO holds their own real, approved Google Ads API
developer relationship and resells query access to it. This is *not*
SERP scraping (contrast their separate Merchant/SERP API products,
which are — deliberately not built here, see docs/DATA_ACQUISITION_
TIERS.md's 2026-09-14 entry for the full reasoning).

Added specifically to route around the real, weeks-long block on
`keyword_planner.py` itself: our own Google Ads API access is stuck at
Test level (Explorer Access rejected twice, no stated reason). This
connector gets the same *kind* of data through a vendor who already
cleared that approval gate — a stopgap/parallel source, not a
replacement; `keyword_planner.py` stays in place and this can be
retired once our own Basic Access comes through. `SOURCE_NAME` is
deliberately distinct ("dataforseo_keywords" vs "keyword_planner") so
both can run side by side and their numbers cross-checked against each
other once ours unblocks.

Feature-flagged off by default, same reasoning as every other real
connector here — turning this on means the operator has their own
DataForSEO account (pay-as-you-go, https://app.dataforseo.com) and API
credentials from the API Access tab (a login/password pair distinct
from the account login — HTTP Basic Auth, not OAuth).

Real money, not a free quota: unlike every other connector's budget
guard here (a *free*-tier ceiling), `dataforseo_daily_keyword_budget`
caps actual dollar spend by capping keyword count/day — pricing is
per-keyword (~$0.00012/keyword) plus a small flat per-task fee, so at
our seed-list scale (6 keywords/run, once/day) this costs a fraction of
a cent/day. The real per-call cost DataForSEO returns is logged by
tasks.py on every run so spend stays visible, not just bounded.

Live-verified 2026-09-14, in two stages. First pass: auth itself worked
correctly but the account returned 403/40104 "Please verify your
account before using the API" — a one-time account-verification step
at app.dataforseo.com, not a code or credentials problem; that same
pass caught a real gap fixed below (this endpoint returns a genuinely
useful {status_code, status_message} JSON body even on 4xx responses,
which a blind `raise_for_status()` would have swallowed into a generic
"403 Forbidden"). Second pass, after the user
completed account verification: real data for all 6 seed keywords,
correct `monthly_searches`-derived trend notes (e.g. "wireless
earbuds" up 87%, "skincare routine" down 62%), real cost of $0.09 for
the batch — in line with the ~$0.00012/keyword pricing researched
before building this. Full round-trip (task → staged_raw_signals)
confirmed in Postgres too.

Request/response shapes below (`location_code`, `language_code`,
`result[].{search_volume, cpc, competition, monthly_searches[].{year,
month, search_volume}}`) are verified field-by-field against
docs.dataforseo.com — one field name is worth flagging explicitly since
it's an easy mix-up with keyword_planner.py: Google Ads API's own
monthly field is `monthly_searches`, DataForSEO's is `search_volume`
*inside* `monthly_searches[]` — same list-of-objects shape, different
inner key.
"""

from __future__ import annotations

import httpx

from app.config import MARKET, settings
from app.raw_archive import archive
from app.quota import try_reserve
from app.query_sets import active_keywords, volume_signal_id

API_URL = "https://api.dataforseo.com/v3/keywords_data/google_ads/search_volume/live"
SOURCE_NAME = "dataforseo_keywords"

# location_code 2840 = United States, 2356 = India — DataForSEO's own docs confirm
# this aligns with Google's geographical targeting IDs, the same
# numeric ID as keyword_planner.py's geoTargetConstants/2840 (just
# without that resource-name prefix, a plain int here instead).
LOCATION_CODE = MARKET.location_code
LANGUAGE_CODE = "en"  # confirmed against DataForSEO's languages reference, not guessed

RECENT_MONTHS = 3  # same month-over-month comparison as keyword_planner.py — see that module for the reasoning


class DataForSeoKeywordsConnector:
    def __init__(self) -> None:
        if not settings.dataforseo_connector_enabled:
            raise RuntimeError(
                "DataForSEO Keywords connector is disabled (dataforseo_connector_enabled=False) — "
                "requires your own DataForSEO account, a deliberate operator decision, not a bug."
            )
        if not settings.dataforseo_login or not settings.dataforseo_password:
            raise RuntimeError(
                "dataforseo_connector_enabled=True but dataforseo_login and/or dataforseo_password "
                "is not set — get them from the API Access tab at https://app.dataforseo.com/api-access "
                "(these are separate from your DataForSEO account login) before this can call anything."
            )
        self.last_cost_usd: float | None = None  # real spend from the most recent call, for tasks.py to log

    async def fetch_signals(self, keywords: list[str] | None = None) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals dicts, non-empty only on total
        failure — one API call covers the whole keyword list in a single
        task, so there is nothing to isolate per keyword)."""
        keywords = keywords or active_keywords()

        if not await try_reserve(SOURCE_NAME, settings.dataforseo_daily_keyword_budget, period="day", cost=len(keywords)):
            return [], ["daily keyword budget exhausted"]

        auth = (settings.dataforseo_login, settings.dataforseo_password)
        payload = [{"keywords": keywords, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE}]

        async with httpx.AsyncClient(auth=auth, timeout=30.0) as client:
            try:
                response = await client.post(API_URL, json=payload)
                # Deliberately not raise_for_status() before reading the
                # body — live-tested 2026-09-14 and caught a real gap:
                # DataForSEO returns a structured, genuinely useful
                # {status_code, status_message} JSON body even on 4xx
                # (e.g. 403 + 40104 "Please verify your account before
                # using the API"), and raise_for_status() would have
                # thrown before that message was ever read, surfacing
                # only a generic "403 Forbidden" instead.
                try:
                    body = response.json()
                except ValueError:
                    response.raise_for_status()
                    raise  # unreachable if raise_for_status already threw; keeps type-checkers happy
                await archive("api", SOURCE_NAME, body)
                if body.get("status_code") != 20000:
                    return [], [f"DataForSEO error {body.get('status_code')}: {body.get('status_message')}"]

                task = (body.get("tasks") or [{}])[0]
                self.last_cost_usd = task.get("cost")
                if task.get("status_code") != 20000:
                    return [], [f"DataForSEO task error {task.get('status_code')}: {task.get('status_message')}"]
                results = task.get("result") or []
            except Exception as exc:  # noqa: BLE001 — the one call this connector makes; isolate its failure like every other connector does
                return [], [str(exc)]

        signals = [s for item in results if (s := _result_to_signal(item)) is not None]
        return signals, []


def _result_to_signal(item: dict) -> dict | None:
    keyword = (item.get("keyword") or "").strip()
    if not keyword:
        return None
    search_volume = int(item.get("search_volume") or 0)

    trend_note = ""
    # DataForSEO lists the months NEWEST first (checked against the stored responses, 2026-10-08),
    # not oldest-to-newest as this comment used to say; sorting means the order cannot matter.
    volumes = sorted(item.get("monthly_searches") or [], key=lambda v: (v.get("year") or 0, v.get("month") or 0))
    if len(volumes) > RECENT_MONTHS:
        # Same naive recent-vs-rest comparison as keyword_planner.py's
        # _idea_to_signal, not a forecast (module docstring there).
        recent = sum(v.get("search_volume") or 0 for v in volumes[-RECENT_MONTHS:]) / RECENT_MONTHS
        older_slice = volumes[:-RECENT_MONTHS]
        older = sum(v.get("search_volume") or 0 for v in older_slice) / max(len(older_slice), 1)
        if older > 0:
            change_pct = round((recent - older) / older * 100)
            direction = "up" if change_pct >= 0 else "down"
            trend_note = f", {direction} {abs(change_pct)}% vs. the prior period"

    return {
        "source": SOURCE_NAME,
        "external_id": volume_signal_id(keyword),
        "raw_text": f"\"{keyword}\" gets an estimated {search_volume:,}/mo searches on Google ({MARKET.google_geo}) via DataForSEO{trend_note}.",
        "engagement": search_volume,
    }
