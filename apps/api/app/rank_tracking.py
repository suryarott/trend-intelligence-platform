"""Where the client's own Amazon listings rank under its phrases (docs/IMPROVEMENT_PLAN_2026-10.md item 2), and the rank tracker built on it
(docs/KEYWORD_RANK_TRACKER_PROMPT.md, phase 1).

Free: read from the Amazon search results the ingestion engine already saves about weekly for every client phrase (amazon_listing_snapshots,
platform-wide, read here for the client's own phrases only). A product is matched by its ASIN, taken from its external id or SKU the same
way the Deals page does. A listing missing from a day's results is "not in the top N" (N = how deep that day's results went), never rank 0.

The rank is the place among the organic results (`organic_rank`, migration 0097): Amazon's sponsored slots are not counted, as sellers
expect. Captures written before 0097 only have the place on the whole page (`rank`, ads included); they are used as they are, flagged
`organic=False`, and a change is only worked out between two readings of the same kind, so an old page place never shows as a fake move.

The rank tracker: per catalogue product, its own phrase plus the phrases the client chose to track (tracked_keywords), with the change since
about a week before, a top-10 / top-50 overview, the phrase's monthly searches and each phrase's history. Only the client's own phrases (its
catalogue products' and market ideas', which the collectors already search: no extra cost) are read. A phrase typed in that is not one of
them shows as "not read yet", even when another client's phrase happens to match it: reading new phrases is a paid option for later, and
whether a phrase is read must not tell one client what another sells.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select

from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, KeywordSearchVolume, Product, TrackedKeyword

ASIN = re.compile(r"^(B0[A-Z0-9]{8}|\d{9}[\dX])$")  # Amazon's own ids (B0...) and the ISBN-10 ids of books
WINDOW_DAYS = 35  # enough history for the four-week change
PAGE_GAP_DAYS = 21  # the Keywords page compares with a capture at least this much older (about four weeks)
EMAIL_GAP_DAYS = 6  # the weekly email compares with about a week ago
EMAIL_MOVE = 5  # places moved before the email mentions it
WEEK_GAP_DAYS = 6  # the rank tracker compares with the capture about a week before (captures come about every 6 days)
HISTORY_DAYS = 180
TOP = 10
S = AmazonListingSnapshot
PLACE = func.coalesce(S.organic_rank, S.rank)  # the organic place, else (rows written before migration 0097) the page place


class ListingRank(BaseModel):
    product_id: str
    product: str
    asin: str
    captured_on: date
    rank: int | None  # None: not in that day's results
    depth: int  # how many results that day went down to
    before_on: date | None
    rank_before: int | None
    change: int | None  # places moved up (positive) or down (negative); None when either reading is missing or they are of different kinds
    organic: bool = False  # the newest reading is the organic place (sponsored slots not counted)


def asin_of(product) -> str | None:
    for value in (product.external_id, product.sku):
        if value and ASIN.match(value.strip().upper()):
            return value.strip().upper()
    return None


def ranks_from(days: dict[date, dict[str, int]], depths: dict[date, int], listings: list[tuple[str, str, str]], gap_days: int,
               organic_days: frozenset[date] | set[date] = frozenset()) -> list[ListingRank]:
    """For one phrase: `days` = {captured_on: {asin: rank}} (only the client's ASINs), `depths` = {captured_on: deepest rank that day},
    `listings` = (product_id, product name, asin), `organic_days` = the captures that have organic places. Compares the newest capture with
    the newest one at least `gap_days` older, when both are of the same kind."""
    if not depths:
        return []
    newest = max(depths)
    before_on = max((d for d in depths if d <= newest - timedelta(days=gap_days)), default=None)
    same_kind = before_on is not None and (newest in organic_days) == (before_on in organic_days)
    out = []
    for product_id, name, asin in listings:
        rank = days.get(newest, {}).get(asin)
        rank_before = days.get(before_on, {}).get(asin) if before_on else None
        change = rank_before - rank if rank is not None and rank_before is not None and same_kind else None
        out.append(ListingRank(product_id=product_id, product=name, asin=asin, captured_on=newest, rank=rank, depth=depths[newest],
                               before_on=before_on, rank_before=rank_before, change=change, organic=newest in organic_days))
    return out


async def _captures(db, phrases: list[str], asins: set[str], since: date):
    """({phrase: {day: depth}}, {phrase: {days with organic places}}, {phrase: {day: {asin: place}}}) for these phrases and ASINs."""
    depth_rows = (await db.execute(
        select(S.phrase, S.captured_on, func.max(PLACE), func.bool_or(S.organic_rank.isnot(None)))
        .where(S.phrase.in_(phrases), S.captured_on >= since).group_by(S.phrase, S.captured_on)
    )).all() if phrases else []
    rank_rows = (await db.execute(
        select(S.phrase, S.captured_on, S.asin, PLACE).where(S.phrase.in_(phrases), S.captured_on >= since, S.asin.in_(asins))
    )).all() if phrases and asins else []
    depths: dict[str, dict[date, int]] = defaultdict(dict)
    organic: dict[str, set[date]] = defaultdict(set)
    for phrase, day, deepest, has_organic in depth_rows:
        depths[phrase][day] = deepest or 0
        if has_organic:
            organic[phrase].add(day)
    days: dict[str, dict[date, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
    for phrase, day, asin, place in rank_rows:
        if place is not None:
            days[phrase][day][asin] = place
    return depths, organic, days


async def listing_ranks(db, phrase_products: dict[str, list], gap_days: int = PAGE_GAP_DAYS, today: date | None = None) -> dict[str, list[ListingRank]]:
    """{phrase: ranks} for the client's phrases whose products have an ASIN. `phrase_products` = {phrase: [Product]}."""
    listings = {ph: [(str(p.id), p.name, a) for p in products if (a := asin_of(p))] for ph, products in phrase_products.items()}
    listings = {ph: items for ph, items in listings.items() if items}
    if not listings:
        return {}
    since = (today or date.today()) - timedelta(days=WINDOW_DAYS)
    asins = {a for items in listings.values() for _, _, a in items}
    depths, organic, days = await _captures(db, list(listings), asins, since)
    return {ph: found for ph, items in listings.items() if (found := ranks_from(days[ph], depths[ph], items, gap_days, organic[ph]))}


# --- the rank tracker ---------------------------------------------------------------------------------------------------------------------

def clean_phrase(raw: str) -> str:
    return " ".join(str(raw or "").lower().split())


class TrackedRank(BaseModel):
    tracked_id: str | None  # None: the product's own phrase, always tracked
    phrase: str
    tag: str | None
    status: str  # ranked | not_found (read, listing not in the top N) | not_read (not a phrase we read, or no read yet) | no_asin
    rank: int | None = None
    depth: int | None = None
    organic: bool = False
    captured_on: date | None = None
    rank_before: int | None = None
    before_on: date | None = None
    change: int | None = None  # places moved up (positive) since about a week before
    monthly_searches: int | None = None


class ProductRanks(BaseModel):
    product_id: str
    product: str
    asin: str | None
    top10: int
    top50: int  # found in the results read (the top 50)
    not_found: int
    not_read: int
    top10_before: int  # phrases in the top 10 about a week before
    phrases: list[TrackedRank]


async def readable_phrases(db) -> set[str]:
    """The client's own phrases the collectors search: its catalogue products' and market ideas' phrases (RLS: this client's products)."""
    rows = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    return {ph for p in rows if (ph := search_keyword(p))}


async def tracker(db, today: date | None = None) -> tuple[list[ProductRanks], set[str]]:
    """Every catalogue product with its tracked phrases ranked, and the phrases that can be tracked for free."""
    today = today or date.today()
    products = (await db.execute(select(Product).where(Product.status == "active").order_by(Product.name))).scalars().all()
    readable = await readable_phrases(db)
    chosen: dict[str, list[TrackedKeyword]] = defaultdict(list)
    for t in (await db.execute(select(TrackedKeyword).order_by(TrackedKeyword.created_at))).scalars().all():
        chosen[str(t.product_id)].append(t)
    wanted: dict[str, list[tuple[str | None, str, str | None]]] = {}  # product id -> [(tracked id, phrase, tag)]
    for p in products:
        own = search_keyword(p)
        pairs = [(None, own, None)] if own else []
        pairs += [(str(t.id), t.phrase, t.tag) for t in chosen.get(str(p.id), []) if t.phrase != own]
        wanted[str(p.id)] = pairs
    all_phrases = {ph for pairs in wanted.values() for _, ph, _ in pairs}
    asins = {a for p in products if (a := asin_of(p))}
    depths, organic, days = await _captures(db, sorted(all_phrases & readable), asins, today - timedelta(days=WINDOW_DAYS))
    volumes = {v.keyword: v.search_volume for v in (await db.execute(
        select(KeywordSearchVolume).where(KeywordSearchVolume.keyword.in_(all_phrases))
    )).scalars().all()} if all_phrases else {}

    out = []
    for p in products:
        asin = asin_of(p)
        rows = []
        for tracked_id, phrase, tag in wanted[str(p.id)]:
            base = {"tracked_id": tracked_id, "phrase": phrase, "tag": tag, "monthly_searches": volumes.get(phrase)}
            if not asin:
                rows.append(TrackedRank(**base, status="no_asin"))
            elif phrase not in readable or not depths.get(phrase):
                rows.append(TrackedRank(**base, status="not_read"))
            else:
                (r,) = ranks_from(days[phrase], depths[phrase], [(str(p.id), p.name, asin)], WEEK_GAP_DAYS, organic[phrase])
                rows.append(TrackedRank(**base, status="ranked" if r.rank is not None else "not_found", rank=r.rank, depth=r.depth,
                                        organic=r.organic, captured_on=r.captured_on, rank_before=r.rank_before, before_on=r.before_on, change=r.change))
        out.append(ProductRanks(
            product_id=str(p.id), product=p.name, asin=asin, phrases=rows,
            top10=sum(1 for r in rows if r.rank is not None and r.rank <= TOP), top50=sum(1 for r in rows if r.rank is not None),
            not_found=sum(1 for r in rows if r.status == "not_found"), not_read=sum(1 for r in rows if r.status == "not_read"),
            top10_before=sum(1 for r in rows if r.rank_before is not None and r.rank_before <= TOP),
        ))
    return out, readable


class RankPoint(BaseModel):
    captured_on: date
    rank: int | None  # None: not in the top `depth` that day (a gap on the chart, never 0)
    depth: int
    organic: bool


async def history(db, product, phrase: str, today: date | None = None) -> list[RankPoint]:
    """One product's place under one phrase at every capture of the last HISTORY_DAYS, oldest first. Empty for a phrase the client does
    not own (see the module note) or a product without an ASIN."""
    asin = asin_of(product)
    if not asin or phrase not in await readable_phrases(db):
        return []
    depths, organic, days = await _captures(db, [phrase], {asin}, (today or date.today()) - timedelta(days=HISTORY_DAYS))
    return [RankPoint(captured_on=d, rank=days[phrase].get(d, {}).get(asin), depth=depths[phrase][d], organic=d in organic[phrase])
            for d in sorted(depths[phrase])]
