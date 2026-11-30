"""Meta ads: the brands running Facebook and Instagram ads for a phrase right now, in the server's market, read from the Meta Ad Library
searches the ingestion engine buys (apps/ingestion-engine app/connectors/meta_ad_library.py, tables meta_ad_searches and meta_ad_snapshots,
migration 0104).

  advertisers      distinct brands (Facebook pages) among the active ads of the newest search
  new_advertisers  of those, the brands whose earliest ad in that search started in the NEW_DAYS before it: brands that just began spending
  top              the TOP brands by number of active ads, each linked to its page in Meta's own Ad Library

Both markets: each server searches its own country (US or IN) and reads only that country's rows. One search reads one page of active
ads ordered by reach (about 30), so the counts describe the biggest advertisers, not every one; `reported_total` is the Library's own count
of matching ads when it gives one. Shown beside the upside score, never part of it (the same rule as app/ad_pressure.py).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode

from pydantic import BaseModel
from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

NEW_DAYS = 7
TOP = 5
LIBRARY = "https://www.facebook.com/ads/library/"


class MetaBrand(BaseModel):
    name: str
    ads: int
    url: str | None  # the brand's ads in Meta's Ad Library; None when the search gave no page id


class MetaAds(BaseModel):
    phrase: str
    country: str
    captured_on: date
    ads: int  # active ads read in the search
    reported_total: int | None
    advertisers: int
    new_advertisers: int
    top: list[MetaBrand]


def library_url(country: str, page_id: str | None) -> str | None:
    """The page's active ads in Meta's public Ad Library, in `country`."""
    if not page_id:
        return None
    return f"{LIBRARY}?{urlencode({'active_status': 'active', 'ad_type': 'all', 'country': country, 'view_all_page_id': page_id})}"


def summarise(phrase: str, country: str, captured_on: date, reported_total: int | None, ads: list[tuple[str | None, str, date | None]]) -> MetaAds:
    """MetaAds for one search from its ads, each (page id, page name, started on). A brand is its page id, else its name."""
    brands: dict[str, dict] = defaultdict(lambda: {"ads": 0, "first": None})
    for page_id, name, started in ads:
        brand = brands[page_id or name]
        brand.update(name=name, page_id=page_id, ads=brand["ads"] + 1)
        if started is not None and (brand["first"] is None or started < brand["first"]):
            brand["first"] = started
    new_since = captured_on - timedelta(days=NEW_DAYS)
    ranked = sorted(brands.values(), key=lambda b: (-b["ads"], b["name"].lower()))
    return MetaAds(
        phrase=phrase, country=country, captured_on=captured_on, ads=len(ads), reported_total=reported_total, advertisers=len(brands),
        new_advertisers=sum(1 for b in brands.values() if b["first"] is not None and b["first"] >= new_since),
        top=[MetaBrand(name=b["name"], ads=b["ads"], url=library_url(country, b["page_id"])) for b in ranked[:TOP]],
    )


# Per phrase: its newest search in the country since `since`, with every ad read in it (none when the search found no ads).
_NEWEST = text(
    """
    WITH newest AS (
        SELECT DISTINCT ON (phrase) phrase, captured_on, reported_total FROM meta_ad_searches
        WHERE country = :country AND phrase = ANY(:phrases) AND captured_on >= :since
        ORDER BY phrase, captured_on DESC
    )
    SELECT n.phrase, n.captured_on, n.reported_total, a.page_id, a.page_name, a.started_on
    FROM newest n LEFT JOIN meta_ad_snapshots a ON a.country = :country AND a.phrase = n.phrase AND a.captured_on = n.captured_on
    ORDER BY n.phrase
    """
).bindparams(bindparam("phrases", type_=ARRAY(String)))


async def meta_ads(db, phrases: set[str], country: str, since: date) -> dict[str, MetaAds]:
    """MetaAds for each phrase searched in `country` since `since`; a phrase never searched there is left out."""
    if not phrases:
        return {}
    searches: dict[str, tuple[date, int | None]] = {}
    ads: dict[str, list] = defaultdict(list)
    for phrase, day, total, page_id, name, started in (await db.execute(_NEWEST, {"phrases": sorted(phrases), "country": country, "since": since})).all():
        searches[phrase] = (day, total)
        if name is not None:
            ads[phrase].append((page_id, name, started))
    return {phrase: summarise(phrase, country, day, total, ads[phrase]) for phrase, (day, total) in searches.items()}
