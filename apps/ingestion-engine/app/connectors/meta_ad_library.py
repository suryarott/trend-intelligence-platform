"""Meta Ad Library: the brands running Facebook and Instagram ads for a phrase right now, in the server's own country.

Source: ScrapeCreators' Ad Library keyword search (`/v1/facebook/adlibrary/search/ads`) called through treg (treg.to), whose /call/ endpoint
injects the provider's key and relays its answer verbatim, billed per call from the team's prepaid treg balance ($0.00188 a search, treg
catalog 2026-11-25). Meta's own Ad Library API returns only political and issue ads for the US and India (ordinary brand ads only for ads
delivered in the EU), so for both markets the only source is a reader of the public Ad Library website: the same Tier 2 vendor-scraping
category as app/connectors/apify_social.py (docs/DATA_ACQUISITION_TIERS.md). The owner checked the provider's terms and approved, 2026-11-26.

Kept: per search, the result count the Library reports; per ad, its id, the advertiser's page id and name, the day it started and the
platforms. Ad text, images and video are never stored: the app links to Meta's own Ad Library page for the brand instead.

One search returns one page of active ads (about 30), ordered by reach, so the brands counted are the top advertisers, not every one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import httpx

from app.config import settings

TOOL_URL = "https://treg.to/call/scrapecreators.x.v1-facebook-adlibrary-search-ads"
COST_PER_SEARCH_USD = 0.00188  # ScrapeCreators' rate through treg, treg catalog 2026-11-25
OUT_OF_BALANCE = 402  # treg: the prepaid balance cannot pay for the call; every later call would be refused too
MAX_NAME = 200


class MetaAdsResponseError(ValueError):
    """The answer is not the Ad Library search shape this parser reads."""


@dataclass
class MetaAdsResult:
    searches: list[dict] = field(default_factory=list)  # one row per phrase searched, for meta_ad_searches
    ads: list[dict] = field(default_factory=list)  # parse_ads rows, for meta_ad_snapshots
    failed: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


def _start_day(value) -> date | None:
    """The day an ad started: the Library gives a Unix time in seconds; anything else is unknown."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc).date()


def _platforms(value) -> list[str]:
    return sorted({p.strip().upper() for p in value if isinstance(p, str) and p.strip()}) if isinstance(value, list) else []


def parse_ads(phrase: str, country: str, captured_on: date, body) -> tuple[dict, list[dict]]:
    """(search row, ad rows) for one search's answer. One row per ad id; an ad without an id or an advertiser name is skipped. Raises
    MetaAdsResponseError when the answer has no list of results, so a changed response is reported, never stored as "no ads"."""
    results = body.get("searchResults") if isinstance(body, dict) else None
    if not isinstance(results, list):
        raise MetaAdsResponseError(f"no searchResults list in the answer (keys: {sorted(body)[:8] if isinstance(body, dict) else type(body).__name__})")
    ads: dict[str, dict] = {}
    for ad in results:
        if not isinstance(ad, dict):
            continue
        ad_id, name = str(ad.get("ad_archive_id") or "").strip(), " ".join(str(ad.get("page_name") or "").split())[:MAX_NAME]
        if not ad_id or not name or ad_id in ads:
            continue
        ads[ad_id] = {
            "captured_on": captured_on, "country": country, "phrase": phrase, "ad_id": ad_id[:64],
            "page_id": str(ad.get("page_id") or "").strip()[:64] or None, "page_name": name,
            "started_on": _start_day(ad.get("start_date")), "platforms": _platforms(ad.get("publisher_platform")),
        }
    total = body.get("searchResultsCount")
    search = {"captured_on": captured_on, "country": country, "phrase": phrase, "ads_returned": len(ads),
              "reported_total": total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None}
    return search, list(ads.values())


class MetaAdLibraryConnector:
    def __init__(self) -> None:
        if not settings.treg_token:
            raise RuntimeError("treg is not configured (TREG_TOKEN)")
        self._headers = {"X-Treg-Token": settings.treg_token}

    async def fetch_for(self, phrases: list[str], captured_on: date) -> MetaAdsResult:
        """One search per phrase, active ads in the server's country. A phrase that fails is listed in `failed`; an empty balance stops
        the run, since every later call would be refused too."""
        result = MetaAdsResult()
        country = settings.market
        async with httpx.AsyncClient(headers=self._headers, timeout=settings.meta_ads_timeout_seconds) as client:
            for index, phrase in enumerate(phrases):
                params = {"query": phrase, "country": country, "status": "ACTIVE", "ad_type": "all"}
                try:
                    response = await client.get(TOOL_URL, params=params)
                except httpx.HTTPError as exc:
                    result.failed.append(f"{phrase}: {type(exc).__name__}: {exc}"[:160])
                    continue
                if response.status_code == OUT_OF_BALANCE:
                    result.failed += [f"{p}: treg balance used up (402)" for p in phrases[index:]]
                    break
                if response.status_code != 200:
                    result.failed.append(f"{phrase}: HTTP {response.status_code} {response.headers.get('X-Treg-Error', '')}".strip()[:160])
                    continue
                result.cost_usd += COST_PER_SEARCH_USD
                try:
                    search, ads = parse_ads(phrase, country, captured_on, response.json())
                except ValueError as exc:  # not JSON, or MetaAdsResponseError
                    result.failed.append(f"{phrase}: {exc}"[:160])
                    continue
                result.searches.append(search)
                result.ads += ads
        return result
