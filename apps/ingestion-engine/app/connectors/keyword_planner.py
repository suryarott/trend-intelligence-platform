"""Google Keyword Planner source adapter — the official Google Ads API's
KeywordPlanIdeaService (GenerateKeywordIdeas). Genuinely Tier 1
(docs/DATA_ACQUISITION_TIERS.md at the repo root): Google's own sanctioned
API for exactly this data, not a scrape and not a vendor intermediary
like amazon.py/tiktok.py.

This replaces an earlier idea of wrapping github.com/iamaris/kwplanner —
investigated and rejected: that project's last commit was 2021, built
against the legacy AdWords API (not Google Ads API), which Google fully
decommissioned in April 2022. There is nothing left to wrap; this
connector is written fresh against the current, actively-maintained
`google-ads` Python client library instead.

Feature-flagged off by default, same reasoning as every other real
connector here — but this one needs more setup than any other:
  1. A Google Ads developer token (manual Google review for real/"Basic"
     access — not instant, unlike a plain API key).
  2. An OAuth2 "Desktop app" client (client_id/client_secret) from Google
     Cloud Console.
  3. A one-time OAuth consent flow to get a refresh token — see
     scripts/generate_google_ads_refresh_token.py in this service, and
     the README's own walkthrough.
All five settings.keyword_planner_* fields are required together; see
config.py's own comment for what each one is.

Not yet live-tested against a real developer token (Basic Access was
still pending Google's review when this was written) — the request/
response shapes below (customer_id, language/geo resource names,
keyword_seed, keyword_idea_metrics.avg_monthly_searches,
.monthly_search_volumes[].{year,month,monthly_searches}) follow Google's
own published API reference exactly, verified field-by-field against
developers.google.com while building this; the first real run against
approved Basic Access is the actual verification, same "built against
docs, not a sandbox" situation reddit.py's/tiktok.py's own docstrings
describe.
"""

from __future__ import annotations

import asyncio

from app.config import settings

SOURCE_NAME = "keyword_planner"

# US / English — matches this platform's US-only MVP scope (the same
# assumption app/ingestion/common.py's language filter already makes on
# the apps/api side). geoTargetConstants/2840 = United States,
# languageConstants/1000 = English — Google's own fixed resource IDs for
# these, not derived from anything.
GEO_TARGET_CONSTANT = "geoTargetConstants/2840"
LANGUAGE_CONSTANT = "languageConstants/1000"

# One or two representative keywords per §14 category, same scale and
# same "starting watchlist, not category coverage" reasoning as
# google_trends.py's SEED_KEYWORDS — reused verbatim so the two Google-
# sourced connectors watch the same terms and their trend reads are
# directly comparable.
SEED_KEYWORDS: list[str] = [
    "running shoes",
    "recovery sandals",
    "skincare routine",
    "protein powder",
    "hiking gear",
    "wireless earbuds",
]

IDEAS_PER_RUN = 20  # cap on how many keyword ideas (seed + suggested) become signals in one run
# A month-over-month comparison, not a slope fit — simple and auditable,
# same spirit as google_trends.py's "up X% relative to the prior period"
# rather than a real forecasting model (this is a raw-signal producer,
# not the trend-detection logic itself — that's apps/api's job, §12/§33).
RECENT_MONTHS = 3


class KeywordPlannerConnector:
    def __init__(self) -> None:
        if not settings.keyword_planner_connector_enabled:
            raise RuntimeError(
                "Keyword Planner connector is disabled (keyword_planner_connector_enabled=False) — "
                "requires your own Google Ads developer token, a deliberate operator decision, not a bug."
            )
        missing = [
            name
            for name, value in (
                ("keyword_planner_developer_token", settings.keyword_planner_developer_token),
                ("keyword_planner_client_id", settings.keyword_planner_client_id),
                ("keyword_planner_client_secret", settings.keyword_planner_client_secret),
                ("keyword_planner_refresh_token", settings.keyword_planner_refresh_token),
                ("keyword_planner_login_customer_id", settings.keyword_planner_login_customer_id),
            )
            if not value
        ]
        if missing:
            raise RuntimeError(
                f"keyword_planner_connector_enabled=True but {', '.join(missing)} not set — "
                "see the ingestion-engine README's Keyword Planner setup walkthrough before this can call anything."
            )

        from google.ads.googleads.client import GoogleAdsClient

        try:
            # Unlike every other connector's client here, this one
            # eagerly validates/refreshes the OAuth token *during
            # construction*, not lazily on first call — verified directly
            # against a real (fake-credential) run while building this:
            # an invalid client_id/secret or a revoked refresh token
            # raises google.auth.exceptions.RefreshError right here, not
            # a generic connection error from the actual API call later.
            # Caught and re-raised as RuntimeError so tasks.py's existing
            # `except RuntimeError` (the same pattern every connector's
            # __init__ failure goes through) still degrades gracefully
            # instead of the raw google-auth exception crashing the task.
            self._client = GoogleAdsClient.load_from_dict(
                {
                    "developer_token": settings.keyword_planner_developer_token,
                    "client_id": settings.keyword_planner_client_id,
                    "client_secret": settings.keyword_planner_client_secret,
                    "refresh_token": settings.keyword_planner_refresh_token,
                    "login_customer_id": settings.keyword_planner_login_customer_id,
                    "use_proto_plus": True,
                }
            )
        except Exception as exc:  # noqa: BLE001 — deliberately broad: any of google-auth's several exception types here means "credentials don't work," not a bug in this code
            raise RuntimeError(
                f"Keyword Planner client failed to initialize — check keyword_planner_client_id/"
                f"_client_secret/_refresh_token/_developer_token are correct and the refresh token "
                f"hasn't been revoked: {exc}"
            ) from exc

        self._customer_id = settings.keyword_planner_customer_id or settings.keyword_planner_login_customer_id

    async def fetch_signals(self, keywords: list[str] | None = None) -> tuple[list[dict], list[str]]:
        """Returns (staged_raw_signals-shaped dicts, non-empty only on
        total failure — this is one API call for the whole seed list, not
        one per keyword like reddit.py/google_trends.py, so there's
        nothing to isolate per-keyword the way those do)."""
        keywords = keywords or SEED_KEYWORDS
        try:
            results = await asyncio.to_thread(self._fetch_ideas, keywords)
        except Exception as exc:  # noqa: BLE001 — the one call this connector makes; isolate its failure the same way every other connector's outermost try does
            return [], [str(exc)]

        signals = [_idea_to_signal(result) for result in results[:IDEAS_PER_RUN]]
        return [s for s in signals if s is not None], []

    def _fetch_ideas(self, keywords: list[str]) -> list:
        service = self._client.get_service("KeywordPlanIdeaService")
        request = self._client.get_type("GenerateKeywordIdeasRequest")
        request.customer_id = self._customer_id
        request.language = LANGUAGE_CONSTANT
        request.geo_target_constants = [GEO_TARGET_CONSTANT]
        request.keyword_plan_network = (
            self._client.enums.KeywordPlanNetworkEnum.GOOGLE_SEARCH_AND_PARTNERS
        )
        request.keyword_seed.keywords.extend(keywords)
        return list(service.generate_keyword_ideas(request=request))


def _idea_to_signal(result) -> dict | None:
    text = (result.text or "").strip()
    if not text:
        return None
    metrics = result.keyword_idea_metrics
    avg_monthly_searches = int(metrics.avg_monthly_searches or 0)

    trend_note = ""
    volumes = list(metrics.monthly_search_volumes)
    if len(volumes) > RECENT_MONTHS:
        # Google returns oldest-to-newest — a naive recent-window-vs-rest
        # comparison, not a forecast (module docstring). Skipped rather
        # than divide-by-zero'd if the older window has no volume at all.
        recent = sum(v.monthly_searches for v in volumes[-RECENT_MONTHS:]) / RECENT_MONTHS
        older = sum(v.monthly_searches for v in volumes[:-RECENT_MONTHS]) / max(len(volumes) - RECENT_MONTHS, 1)
        if older > 0:
            change_pct = round((recent - older) / older * 100)
            direction = "up" if change_pct >= 0 else "down"
            trend_note = f", {direction} {abs(change_pct)}% vs. the prior period"

    return {
        "source": SOURCE_NAME,
        "external_id": f"keyword-{text}",
        "raw_text": f"\"{text}\" gets an estimated {avg_monthly_searches:,}/mo searches on Google (US){trend_note}.",
        "engagement": avg_monthly_searches,
    }
