"""Ad pressure: how much of a marketplace search is bought with ads, per search phrase. Sellers read a search where a third of the
results are sponsored as a crowded, expensive one to enter; competitors' real ad spend is not public anywhere, so this share is the
measurable stand-in.

  share  sponsored listings / (sponsored + organic listings) on the newest day the phrase was searched

Both markets, with no market filter here: the ingestion engine buys each search on the server's own Amazon (amazon.com on a US server,
amazon.in on an India server; apps/ingestion-engine app/connectors/amazon_products.py LANGUAGE_CODE) and keeps the organic rows in
amazon_listing_snapshots and the sponsored rows in amazon_sponsored_snapshots (migration 0098). Days before sponsored rows were first
collected are never read: they would show 0% for a search that had ads.

Shown beside the upside score, never part of it: whether a crowded ad auction predicts anything is not measured (the same rule as
marketplace momentum, app/marketplace_momentum.py).
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel
from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

MIN_RESULTS = 10  # fewer listings than this on a search: one ad more or less swings the share too far to mean anything


class AdPressure(BaseModel):
    phrase: str
    captured_on: date
    sponsored: int
    results: int  # sponsored + organic
    share: float  # 0-1


def sponsored_share(organic: int, sponsored: int) -> float | None:
    """The sponsored share of a search's listings, None when the search had too few listings to say."""
    if organic < 0 or sponsored < 0:
        raise ValueError(f"listing counts cannot be negative: organic={organic}, sponsored={sponsored}")
    total = organic + sponsored
    return round(sponsored / total, 3) if total >= MIN_RESULTS else None


# Per phrase: its newest search day since `since` that is not older than the first sponsored row, with both counts on that day.
_NEWEST_COUNTS = text(
    """
    WITH newest AS (
        SELECT phrase, max(captured_on) AS day FROM amazon_listing_snapshots
        WHERE phrase = ANY(:phrases) AND captured_on >= :since
          AND captured_on >= (SELECT min(captured_on) FROM amazon_sponsored_snapshots)
        GROUP BY phrase
    )
    SELECT n.phrase, n.day,
           (SELECT count(DISTINCT l.asin) FROM amazon_listing_snapshots l WHERE l.phrase = n.phrase AND l.captured_on = n.day) AS organic,
           (SELECT count(DISTINCT s.asin) FROM amazon_sponsored_snapshots s WHERE s.phrase = n.phrase AND s.captured_on = n.day) AS sponsored
    FROM newest n
    """
).bindparams(bindparam("phrases", type_=ARRAY(String)))


async def amazon_ad_pressure(db, phrases: set[str], since: date) -> dict[str, AdPressure]:
    """Ad pressure for each phrase searched on Amazon since `since`; a phrase with no usable search is left out."""
    if not phrases:
        return {}
    out: dict[str, AdPressure] = {}
    for phrase, day, organic, sponsored in (await db.execute(_NEWEST_COUNTS, {"phrases": sorted(phrases), "since": since})).all():
        share = sponsored_share(organic, sponsored)
        if share is not None:
            out[phrase] = AdPressure(phrase=phrase, captured_on=day, sponsored=sponsored, results=organic + sponsored, share=share)
    return out
