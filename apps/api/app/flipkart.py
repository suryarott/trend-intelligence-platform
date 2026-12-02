"""The client's own Flipkart listing in Flipkart's search results (India): where it ranks under the client's phrases.

Free: read from the Flipkart searches the product scraper already makes every day for the India keyword file, client phrases first (its
adapters/search.py, crawler/sites.csv), saved in marketplace_listing_snapshots (marketplace `flipkart`, page_type `search`, query = the
phrase) by the ingestion engine's scrape_feed.py. A listing is matched by its FSN (Flipkart's product id, products.flipkart_fsn, migration
0108): rows read from 2026-12-02 carry it as product_id, older ones in their link's `pid=`.

The place is the product's place on Flipkart's page as the scraper read it, ads included (Flipkart's search cards carry no ad label the
scraper keeps). Flipkart reshuffles page one daily (the scraper's backend/signals.py: on 2026-11-09 half of its top 10 changed from the day
before), so a place is `held` only when the listing was also in the reading before, and a change is worked out only for a held place.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import func, or_, select

from app.catalog_fields import FSN
from app.models import MarketplaceListingSnapshot

MARKETPLACE, COUNTRY, PAGE_TYPE = "flipkart", "IN", "search"
PID = re.compile(r"[?&]pid=([A-Z0-9]{16})(?:&|$)")
M = MarketplaceListingSnapshot


class FlipkartRank(BaseModel):
    captured_on: date
    rank: int | None  # None: not in that day's results
    depth: int  # how far down that day's results were read
    held: bool  # also in the results of the reading before
    before_on: date | None
    rank_before: int | None
    change: int | None  # places moved up (positive) since about a week before; only for a held place


@dataclass
class Readings:
    """One phrase's Flipkart searches: {day: deepest place read}, {day: {fsn: best place}}."""
    depths: dict[date, int] = field(default_factory=dict)
    places: dict[date, dict[str, int]] = field(default_factory=lambda: defaultdict(dict))


def row_fsn(product_id: str, url: str | None) -> str | None:
    """The FSN of a stored Flipkart row: its product_id when that is one, else the `pid=` of its link, else None."""
    if FSN.match(product_id or ""):
        return product_id
    match = PID.search(url or "")
    return match.group(1) if match else None


def add_row(readings: dict[str, Readings], phrase: str, day: date, place: int, product_id: str, url: str | None) -> None:
    r = readings.setdefault(phrase, Readings())
    r.depths[day] = max(r.depths.get(day, 0), place)
    if (fsn := row_fsn(product_id, url)) and place < r.places[day].get(fsn, place + 1):
        r.places[day][fsn] = place


async def readings(db, phrases: list[str], since: date, after: dict[str, date] | None = None) -> dict[str, Readings]:
    """{phrase: Readings} of the Flipkart searches of these phrases since `since`. `after` = {phrase: day}: reads of that phrase on or
    before the day are dropped (a phrase the client tracks but does not own; see app/rank_tracking.py)."""
    if not phrases:
        return {}
    rows = (await db.execute(
        select(M.query, M.captured_on, M.rank, M.product_id, M.url)
        .where(M.marketplace == MARKETPLACE, M.country == COUNTRY, M.page_type == PAGE_TYPE, M.query.in_(phrases), M.captured_on >= since)
    )).all()
    out: dict[str, Readings] = {}
    for phrase, day, place, product_id, url in rows:
        if after and phrase in after and day <= after[phrase]:
            continue
        add_row(out, phrase, day, place, product_id, url)
    return out


def rank_of(r: Readings | None, fsn: str, gap_days: int) -> FlipkartRank | None:
    """The listing's place on the newest reading, compared with the newest reading at least `gap_days` older. None without readings."""
    if r is None or not r.depths:
        return None
    days = sorted(r.depths, reverse=True)
    newest, previous = days[0], days[1] if len(days) > 1 else None
    rank = r.places.get(newest, {}).get(fsn)
    held = rank is not None and previous is not None and fsn in r.places.get(previous, {})
    before_on = next((d for d in days if d <= newest - timedelta(days=gap_days)), None)
    rank_before = r.places.get(before_on, {}).get(fsn) if before_on else None
    change = rank_before - rank if held and rank_before is not None else None
    return FlipkartRank(captured_on=newest, rank=rank, depth=r.depths[newest], held=held, before_on=before_on, rank_before=rank_before,
                        change=change)


# --- listing gaps: the top Flipkart titles for a phrase and the client's own live title (app/routers/keywords.py) -------------------

TOP_N = 10  # the top listings read for a phrase, as for Amazon (app/listing_keywords.py)


async def top_titles(db, phrase: str, since: date) -> tuple[date | None, list[str]]:
    """(day read, titles of the top TOP_N listings) on the newest Flipkart search of `phrase` since `since`, one title per listing."""
    where = (M.marketplace == MARKETPLACE, M.country == COUNTRY, M.page_type == PAGE_TYPE, M.query == phrase, M.captured_on >= since)
    newest = await db.scalar(select(func.max(M.captured_on)).where(*where))
    if newest is None:
        return None, []
    rows = (await db.execute(select(M.product_id, M.title).where(*where, M.captured_on == newest).order_by(M.rank))).all()
    best: dict[str, str] = {}
    for product_id, title in rows:  # rank order: a listing twice on a page keeps its best place
        best.setdefault(product_id, title)
    return newest, list(best.values())[:TOP_N]


async def live_title(db, fsn: str | None, since: date) -> str | None:
    """The client's own Flipkart title as a Flipkart search last showed it since `since`, if it showed at all."""
    if not fsn:
        return None
    return await db.scalar(
        select(M.title).where(M.marketplace == MARKETPLACE, M.country == COUNTRY, M.captured_on >= since,
                              or_(M.product_id == fsn, M.url.like(f"%pid={fsn}%")))
        .order_by(M.captured_on.desc()).limit(1))
