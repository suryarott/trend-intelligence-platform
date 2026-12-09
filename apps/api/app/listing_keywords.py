"""Missing keywords in a client's listing title: the words the top-ranked Amazon listings use for a phrase, and the words shoppers search
around it (Google and Amazon keywords with volume, Amazon's related searches), that the client's own title does not have yet.

Free: read only from data already collected for the client's phrases. The top listings and the client's live title come from the Amazon
search results saved weekly (amazon_listing_snapshots, organic only: amazon.com on the US server, amazon.in on the India server); the
searched keywords from the weekly keyword read (keyword_dynamics, the server's market); related searches from amazon_related_searches.
A term needs MIN_TOP_LISTINGS of the top TOP_N titles, so one competitor's brand name does not show as a gap. Words are compared as
lower-case tokens with a plain plural folded ("beds" = "bed"), so a gap is never just a spelling of a word the title already has.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from itertools import pairwise

from pydantic import BaseModel
from sqlalchemy import func, select

from app.models import AmazonListingSnapshot, AmazonRelatedSearch, KeywordDynamic

TOP_N = 10  # the top organic listings read for a phrase
MIN_TOP_LISTINGS = 3  # of them, how many must use a term before it counts
GAPS_SHOWN = 20
WINDOW_DAYS = 60  # captures older than this are not used
STOPWORDS = frozenset(
    "a an and are as at by for from in into is it of on or the to with without your you our new pack set pcs piece pieces "
    "x cm mm inch inches ft oz lb lbs ml l kg g".split()
)
_TOKEN = re.compile(r"[a-z0-9]+(?:['-][a-z0-9]+)*")
S = AmazonListingSnapshot
PLACE = func.coalesce(S.organic_rank, S.rank)


class KeywordGap(BaseModel):
    term: str
    missing: list[str]  # the words of the term the title does not have
    sources: list[str]  # top_listings | google | amazon | related
    in_top_listings: int | None  # how many of the top listings' titles use it
    search_volume: int | None  # monthly searches, the highest of its keyword reads
    change_pct: float | None  # Google's 3-month change, when read
    in_description: bool  # already in the product description: worth moving into the title


def _fold(token: str) -> str:
    """A plain plural folded to its singular ("beds" -> "bed"); "glass", "bus" and short words are left alone."""
    return token[:-1] if len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")) else token


def words(text: str) -> list[str | None]:
    """The text's tokens in order, folded; a stop word or a bare number is None, so it still breaks a two-word phrase."""
    return [None if t in STOPWORDS or t.isdigit() else _fold(t) for t in _TOKEN.findall((text or "").lower())]


def title_terms(title: str) -> set[str]:
    """The single words and adjacent two-word phrases of a title."""
    ws = words(title)
    return {w for w in ws if w} | {f"{a} {b}" for a, b in pairwise(ws) if a and b}


def top_listing_counts(titles: list[str]) -> dict[str, int]:
    """{term: how many of these titles use it}, for terms used by at least MIN_TOP_LISTINGS of them."""
    counts: dict[str, int] = {}
    for title in titles:
        for term in title_terms(title):
            counts[term] = counts.get(term, 0) + 1
    return {term: n for term, n in counts.items() if n >= MIN_TOP_LISTINGS}


def keyword_gaps(title: str, description: str, titles: list[str], keywords: list[tuple[str, str, int | None, float | None]],
                 related: list[str]) -> tuple[list[KeywordGap], list[str]]:
    """(gaps, covered): the terms missing from `title`, and the top listings' common terms it already has. `keywords` =
    (keyword, marketplace, monthly searches, 3-month change). Ordered by how many sources agree, then top-listing use, then volume."""
    own = {w for w in words(title) if w}
    described = {w for w in words(description) if w}
    gaps: dict[str, KeywordGap] = {}

    def add(raw: str, source: str, in_top: int | None = None, volume: int | None = None, change: float | None = None) -> None:
        content = [w for w in words(raw) if w]
        missing = [w for w in dict.fromkeys(content) if w not in own]
        if not missing:
            return
        key = " ".join(content)
        gap = gaps.setdefault(key, KeywordGap(term=key, missing=missing, sources=[], in_top_listings=None, search_volume=None, change_pct=None,
                                              in_description=all(w in described for w in missing)))
        if source not in gap.sources:
            gap.sources.append(source)
        if in_top is not None:
            gap.in_top_listings = in_top
        if volume is not None and volume > (gap.search_volume or -1):
            gap.search_volume = volume
        if change is not None and gap.change_pct is None:
            gap.change_pct = change

    counts = top_listing_counts(titles)
    for term, n in counts.items():
        add(term, "top_listings", in_top=n)
    for keyword, marketplace, volume, change in keywords:
        add(keyword, marketplace, volume=volume, change=change)
    for phrase in related:
        add(phrase, "related")
    covered = sorted((t for t in counts if all(w in own for w in t.split())), key=lambda t: (-counts[t], t))
    ordered = sorted(gaps.values(), key=lambda g: (-len(g.sources), -(g.in_top_listings or 0), -(g.search_volume or 0), g.term))
    return ordered[:GAPS_SHOWN], covered


def read_since(today: date | None, after: date | None = None) -> date:
    """The first day a read may be used: within WINDOW_DAYS, and after `after` (the day a client started tracking a phrase that is not
    its own: another client may read the same phrase, see app/rank_tracking.py)."""
    since = (today or date.today()) - timedelta(days=WINDOW_DAYS)
    return since if after is None else max(since, after + timedelta(days=1))


async def live_title(db, asin: str | None, today: date | None = None) -> str | None:
    """The client's own listing title as Amazon last showed it in a saved search, if it showed at all."""
    if not asin:
        return None
    return await db.scalar(select(S.title).where(S.asin == asin, S.title.isnot(None), S.captured_on >= read_since(today))
                           .order_by(S.captured_on.desc()).limit(1))


async def top_titles(db, phrase: str, after: date | None = None, today: date | None = None, n: int | None = TOP_N) -> tuple[date | None, list[str]]:
    """(day read, titles of the top `n` organic listings, all of them for None) on the newest read of `phrase`."""
    newest = await db.scalar(select(func.max(S.captured_on)).where(S.phrase == phrase, S.captured_on >= read_since(today, after)))
    if newest is None:
        return None, []
    rows = (await db.execute(select(S.title).where(S.phrase == phrase, S.captured_on == newest, S.title.isnot(None))
                             .order_by(PLACE).limit(n))).scalars().all()
    return newest, list(rows)


async def searched_keywords(db, phrase: str, after: date | None = None, today: date | None = None) -> list[tuple[str, str, int | None, float | None]]:
    """(keyword, marketplace, monthly searches, 3-month change) from the newest keyword read of `phrase`."""
    k = KeywordDynamic
    newest = await db.scalar(select(func.max(k.captured_on)).where(k.phrase == phrase, k.captured_on >= read_since(today, after)))
    if newest is None:
        return []
    rows = (await db.execute(select(k.keyword, k.marketplace, k.search_volume, k.change_3m_pct).where(k.phrase == phrase, k.captured_on == newest))).all()
    return [(kw, market, volume, None if change is None else float(change)) for kw, market, volume, change in rows]


async def related_searches(db, phrase: str, after: date | None = None, today: date | None = None) -> list[str]:
    """Amazon's related searches on the newest read of `phrase`, in Amazon's order."""
    a = AmazonRelatedSearch
    newest = await db.scalar(select(func.max(a.captured_on)).where(a.phrase == phrase, a.captured_on >= read_since(today, after)))
    if newest is None:
        return []
    return list((await db.execute(select(a.related).where(a.phrase == phrase, a.captured_on == newest).order_by(a.position))).scalars().all())
