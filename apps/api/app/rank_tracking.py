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
catalogue products' and market ideas', which the collectors already search: no extra cost) are read, plus (phase 3) the phrases the client
tracks itself, which the Amazon collector reads while the paid `rank_tracker_new_phrases` switch is on. For a tracked phrase only reads dated
after the day the client started tracking it are shown (a read earlier that same day was not made for it): another client may track the same phrase, and whether a phrase was already
being read must not tell one client what another follows.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import func, select

from app import flipkart, google_ranks
from app.config import settings
from app.flipkart import FlipkartRank
from app.google_ranks import GoogleRank
from app.seo_tips import Tip
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, AmazonSponsoredSnapshot, KeywordSearchVolume, Product, TrackedCompetitor, TrackedKeyword

ASIN = re.compile(r"^(B0[A-Z0-9]{8}|\d{9}[\dX])$")  # Amazon's own ids (B0...) and the ISBN-10 ids of books
WINDOW_DAYS = 35  # enough history for the four-week change
PAGE_GAP_DAYS = 21  # the Keywords page compares with a capture at least this much older (about four weeks)
EMAIL_GAP_DAYS = 6  # the weekly email compares with about a week ago
EMAIL_MOVE = 5  # places moved before the email mentions it
WEEK_GAP_DAYS = 6  # the rank tracker compares with the capture about a week before (captures come about every 6 days)
HISTORY_DAYS = 180
TOP = 10
PAGE1 = 16  # [ASSUMPTION] Amazon's desktop page 1 holds about 16-22 organic results; 16 is the cautious end (app/page1.py)
MIN_MOVE = 3  # places moved before a rank event is kept at all; an alert rule can ask for more (app/tasks/rank_events.py)
ABOVE_SHOWN = 3  # listings shown above the client's own, to pick competitors from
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


def _trim(captures, since_by_phrase: dict[str, date]):
    """Drop the reads of a tracked phrase dated on or before the day the client started tracking it (see the module note)."""
    depths, organic, days = captures
    for phrase, since in since_by_phrase.items():
        for d in [d for d in depths.get(phrase, {}) if d <= since]:
            depths[phrase].pop(d)
            days[phrase].pop(d, None)
            organic[phrase].discard(d)
    return depths, organic, days


async def tracked_since(db, readable: set[str]) -> dict[str, date]:
    """{phrase: the day this client started tracking it} for its tracked phrases that are not among its own phrases (RLS: this client)."""
    out: dict[str, date] = {}
    for phrase, created in (await db.execute(select(TrackedKeyword.phrase, TrackedKeyword.created_at))).all():
        if phrase not in readable:
            out[phrase] = min(out.get(phrase, created.date()), created.date())
    return out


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


class CompetitorRank(BaseModel):
    asin: str
    label: str | None
    rank: int | None  # None: not in the organic results read
    change: int | None
    sponsored_rank: int | None  # its best place as an ad on the page, if it had one


class Listing(BaseModel):
    asin: str
    title: str | None
    rank: int


class Competitor(BaseModel):
    id: str
    asin: str
    label: str | None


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
    sponsored_rank: int | None = None  # the client's own listing as an ad: its best place on the page
    sponsored_slots: int | None = None  # ads on page 1 of the newest read
    competitors: list[CompetitorRank] = []
    above: list[Listing] = []  # the listings ranking above the client's own (the top ones when it is not found), to pick competitors from
    flipkart: FlipkartRank | None = None  # India: the client's Flipkart listing under the same phrase (app/flipkart.py)
    google: GoogleRank | None = None  # the client's website in Google's results for the phrase (app/google_ranks.py), when it set one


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
    competitors: list[Competitor] = []
    flipkart_fsn: str | None = None
    tips: list[Tip] = []  # app/seo_tips.py, most useful first (filled by the rank tracker page)


async def readable_phrases(db) -> set[str]:
    """The client's own phrases the collectors search: its catalogue products' and market ideas' phrases (RLS: this client's products)."""
    rows = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    return {ph for p in rows if (ph := search_keyword(p))}


def typical_gap(depths: dict[str, dict[date, int]], default: int = WEEK_GAP_DAYS) -> int:
    """The most common number of days between a phrase's last two reads: how often phrases are really read (weekly unless set daily)."""
    gaps = [(a - b).days for d in depths.values() if len(d) >= 2 for a, b in [sorted(d, reverse=True)[:2]]]
    return max(set(gaps), key=gaps.count) if gaps else default


def page1_ads(places) -> int:
    """How many of a read's ads (places on the whole result list, ads counted) sit on page 1: before the PAGE1-th organic result."""
    n = 0
    for ads_before, place in enumerate(sorted(places)):
        if place - 1 - ads_before >= PAGE1:  # organic results above this ad
            break
        n += 1
    return n


async def tracker(db, today: date | None = None, website: str | None = None) -> tuple[list[ProductRanks], set[str], int]:
    """Every catalogue product with its tracked phrases ranked, the phrases that can be tracked for free, and how many days apart
    phrases are read. With the client's `website`, each phrase also gets its Google place."""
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
    rivals: dict[str, list[TrackedCompetitor]] = defaultdict(list)
    for c in (await db.execute(select(TrackedCompetitor).order_by(TrackedCompetitor.created_at))).scalars().all():
        rivals[str(c.product_id)].append(c)
    all_phrases = {ph for pairs in wanted.values() for _, ph, _ in pairs}
    since_by_phrase = await tracked_since(db, readable)
    to_read = sorted((all_phrases & readable) | set(since_by_phrase))
    asins = {a for p in products if (a := asin_of(p))} | {c.asin for cs in rivals.values() for c in cs}
    since = today - timedelta(days=WINDOW_DAYS)
    depths, organic, days = _trim(await _captures(db, to_read, asins, since), since_by_phrase)
    newest = {ph: max(d) for ph, d in depths.items() if d}
    on_flipkart = settings.market == "IN" and any(p.flipkart_fsn for p in products)
    fk = await flipkart.readings(db, to_read, since, since_by_phrase) if on_flipkart else {}
    google = await google_ranks.readings(db, to_read, since, since_by_phrase) if website else {}
    ads: dict[str, dict[str, int]] = defaultdict(dict)  # phrase -> {asin: sponsored page place} on the phrase's newest capture
    tops: dict[str, list[Listing]] = defaultdict(list)  # phrase -> the top listings of its newest capture
    if newest:
        for phrase, day, asin, page in (await db.execute(select(AmazonSponsoredSnapshot.phrase, AmazonSponsoredSnapshot.captured_on,
                AmazonSponsoredSnapshot.asin, AmazonSponsoredSnapshot.page_rank).where(AmazonSponsoredSnapshot.phrase.in_(list(newest)),
                AmazonSponsoredSnapshot.captured_on >= since))).all():
            if day == newest[phrase]:
                ads[phrase][asin] = page
        for phrase, day, asin, title, place in (await db.execute(select(S.phrase, S.captured_on, S.asin, S.title, PLACE).where(
                S.phrase.in_(list(newest)), S.captured_on >= since, PLACE <= TOP).order_by(PLACE))).all():
            if day == newest[phrase]:
                tops[phrase].append(Listing(asin=asin, title=(title or "")[:120] or None, rank=place))
    volumes = {v.keyword: v.search_volume for v in (await db.execute(
        select(KeywordSearchVolume).where(KeywordSearchVolume.keyword.in_(all_phrases))
    )).scalars().all()} if all_phrases else {}

    out = []
    for p in products:
        asin = asin_of(p)
        rows = []
        for tracked_id, phrase, tag in wanted[str(p.id)]:
            base = {"tracked_id": tracked_id, "phrase": phrase, "tag": tag, "monthly_searches": volumes.get(phrase),
                    "flipkart": flipkart.rank_of(fk.get(phrase), p.flipkart_fsn, WEEK_GAP_DAYS) if p.flipkart_fsn else None,
                    "google": google_ranks.google_rank(google.get(phrase), website, WEEK_GAP_DAYS) if website else None}
            if not asin:
                rows.append(TrackedRank(**base, status="no_asin"))
            elif not depths.get(phrase):  # a new phrase not read yet (or its switch is off)
                rows.append(TrackedRank(**base, status="not_read"))
            else:
                mine = rivals.get(str(p.id), [])
                ranked = ranks_from(days[phrase], depths[phrase], [(str(p.id), p.name, asin)] + [(str(c.id), c.label or c.asin, c.asin) for c in mine],
                                    WEEK_GAP_DAYS, organic[phrase])
                r, theirs = ranked[0], ranked[1:]
                skip = {asin} | {c.asin for c in mine}
                above = [x for x in tops[phrase] if x.asin not in skip and (r.rank is None or x.rank < r.rank)][:ABOVE_SHOWN]
                rows.append(TrackedRank(
                    **base, status="ranked" if r.rank is not None else "not_found", rank=r.rank, depth=r.depth, organic=r.organic,
                    captured_on=r.captured_on, rank_before=r.rank_before, before_on=r.before_on, change=r.change,
                    sponsored_rank=ads[phrase].get(asin), sponsored_slots=page1_ads(ads[phrase].values()), above=above,
                    competitors=[CompetitorRank(asin=c.asin, label=c.label, rank=t.rank, change=t.change, sponsored_rank=ads[phrase].get(c.asin))
                                 for c, t in zip(mine, theirs)],
                ))
        out.append(ProductRanks(
            product_id=str(p.id), product=p.name, asin=asin, phrases=rows,
            top10=sum(1 for r in rows if r.rank is not None and r.rank <= TOP), top50=sum(1 for r in rows if r.rank is not None),
            not_found=sum(1 for r in rows if r.status == "not_found"), not_read=sum(1 for r in rows if r.status == "not_read"),
            top10_before=sum(1 for r in rows if r.rank_before is not None and r.rank_before <= TOP),
            competitors=[Competitor(id=str(c.id), asin=c.asin, label=c.label) for c in rivals.get(str(p.id), [])], flipkart_fsn=p.flipkart_fsn,
        ))
    return out, readable, typical_gap(depths)


def event_kinds(r: TrackedRank | GoogleRank, page1: int | None = PAGE1) -> list[str]:
    """The rank events one tracked phrase's newest reading raises against the one about a week before. A move, or crossing into or out of
    the top 10, needs two readings of the same kind (`change` is set only then); dropping out of or coming back into the results does not.
    `page1`: where page 1 ends below the top 10 (Amazon); None for Google, whose page 1 is the top 10."""
    if r.status not in ("ranked", "not_found") or r.before_on is None:
        return []
    kinds = []
    if r.change is not None:
        if r.change >= MIN_MOVE:
            kinds.append("moved_up")
        elif r.change <= -MIN_MOVE:
            kinds.append("moved_down")
        if r.rank <= TOP < r.rank_before:
            kinds.append("entered_top10")
        elif page1 is not None and r.rank <= page1 < r.rank_before:
            kinds.append("entered_page1")
        elif r.rank_before <= TOP < r.rank:
            kinds.append("left_top10")
    elif r.rank is None and r.rank_before is not None:
        kinds.append("dropped_out")
    elif r.rank is not None and r.rank_before is None:
        kinds.append("found")
    return kinds


class RankPoint(BaseModel):
    captured_on: date
    rank: int | None  # None: not in the top `depth` that day (a gap on the chart, never 0)
    depth: int
    organic: bool


async def history(db, product, phrase: str, today: date | None = None) -> list[RankPoint]:
    """One product's place under one phrase at every capture of the last HISTORY_DAYS, oldest first. Empty for a phrase the client does
    not own (see the module note) or a product without an ASIN."""
    asin = asin_of(product)
    readable = await readable_phrases(db)
    since_by_phrase = {k: v for k, v in (await tracked_since(db, readable)).items() if k == phrase}
    if not asin or (phrase not in readable and not since_by_phrase):
        return []
    depths, organic, days = _trim(await _captures(db, [phrase], {asin}, (today or date.today()) - timedelta(days=HISTORY_DAYS)), since_by_phrase)
    return [RankPoint(captured_on=d, rank=days[phrase].get(d, {}).get(asin), depth=depths[phrase][d], organic=d in organic[phrase])
            for d in sorted(depths[phrase])]
