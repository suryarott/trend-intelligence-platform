"""Where the client's own Amazon listings rank under its phrases (docs/IMPROVEMENT_PLAN_2026-10.md item 2).

Free: read from the Amazon search results the ingestion engine already saves daily for every client phrase (amazon_listing_snapshots,
platform-wide, read here for the client's own phrases only). A product is matched by its ASIN, taken from its external id or SKU the same
way the Deals page does. A listing missing from a day's results is "not in the top N" (N = how deep that day's results went), never rank 0.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select

from app.models import AmazonListingSnapshot

ASIN = re.compile(r"^(B0[A-Z0-9]{8}|\d{9}[\dX])$")  # Amazon's own ids (B0...) and the ISBN-10 ids of books
WINDOW_DAYS = 35  # enough history for the four-week change
PAGE_GAP_DAYS = 21  # the page compares with a capture at least this much older (about four weeks)
EMAIL_GAP_DAYS = 6  # the weekly email compares with about a week ago
EMAIL_MOVE = 5  # places moved before the email mentions it


class ListingRank(BaseModel):
    product_id: str
    product: str
    asin: str
    captured_on: date
    rank: int | None  # None: not in that day's results
    depth: int  # how many results that day went down to
    before_on: date | None
    rank_before: int | None
    change: int | None  # places moved up (positive) or down (negative); None when either reading is missing


def asin_of(product) -> str | None:
    for value in (product.external_id, product.sku):
        if value and ASIN.match(value.strip().upper()):
            return value.strip().upper()
    return None


def ranks_from(days: dict[date, dict[str, int]], depths: dict[date, int], listings: list[tuple[str, str, str]], gap_days: int) -> list[ListingRank]:
    """For one phrase: `days` = {captured_on: {asin: rank}} (only the client's ASINs), `depths` = {captured_on: deepest rank that day},
    `listings` = (product_id, product name, asin). Compares the newest capture with the newest one at least `gap_days` older."""
    if not depths:
        return []
    newest = max(depths)
    before_on = max((d for d in depths if d <= newest - timedelta(days=gap_days)), default=None)
    out = []
    for product_id, name, asin in listings:
        rank = days.get(newest, {}).get(asin)
        rank_before = days.get(before_on, {}).get(asin) if before_on else None
        change = rank_before - rank if rank is not None and rank_before is not None else None
        out.append(ListingRank(product_id=product_id, product=name, asin=asin, captured_on=newest, rank=rank, depth=depths[newest],
                               before_on=before_on, rank_before=rank_before, change=change))
    return out


async def listing_ranks(db, phrase_products: dict[str, list], gap_days: int = PAGE_GAP_DAYS, today: date | None = None) -> dict[str, list[ListingRank]]:
    """{phrase: ranks} for the client's phrases whose products have an ASIN. `phrase_products` = {phrase: [Product]}."""
    listings = {ph: [(str(p.id), p.name, a) for p in products if (a := asin_of(p))] for ph, products in phrase_products.items()}
    listings = {ph: items for ph, items in listings.items() if items}
    if not listings:
        return {}
    since = (today or date.today()) - timedelta(days=WINDOW_DAYS)
    s = AmazonListingSnapshot
    depth_rows = (await db.execute(
        select(s.phrase, s.captured_on, func.max(s.rank)).where(s.phrase.in_(list(listings)), s.captured_on >= since).group_by(s.phrase, s.captured_on)
    )).all()
    asins = {a for items in listings.values() for _, _, a in items}
    rank_rows = (await db.execute(
        select(s.phrase, s.captured_on, s.asin, s.rank).where(s.phrase.in_(list(listings)), s.captured_on >= since, s.asin.in_(asins))
    )).all()
    depths: dict[str, dict[date, int]] = defaultdict(dict)
    for phrase, day, deepest in depth_rows:
        depths[phrase][day] = deepest or 0
    days: dict[str, dict[date, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
    for phrase, day, asin, rank in rank_rows:
        if rank is not None:
            days[phrase][day][asin] = rank
    return {ph: found for ph, items in listings.items() if (found := ranks_from(days[ph], depths[ph], items, gap_days))}
