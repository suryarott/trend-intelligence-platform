"""Discovery — searches that are rising next to the client's own products and market ideas.

Google's "rising related queries" are collected for every client phrase (the Google Trends collector, each
a signal "<query> is a rising search query related to <phrase>", see apps/ingestion-engine). They are public
Google numbers, the same for everyone; this page only picks the ones found under THIS client's phrases, so a
client never sees another client's phrases. Signals the relevance filter dropped (is_spam) are left out.

Per rising search:
  growth_pct   Google's own measure on the newest day it was seen, against the prior period. 5000 means
               "5,000% or more" (Google's "Breakout"); on a tiny base a big percentage is noise, so the
               page shows the number and how many days it was seen, and ranks by neither as a promise.
  new_words    what the search adds to the client's phrase ("eco friendly" in "best eco friendly yoga mat")
  in_catalogue those added words all appear in the names or descriptions of the client's products under THIS phrase
  shares_words the search has a word in common with the phrase. Without one it is almost always a brand, store or
               model ("petco" under "dog bowl"): 36 of the 38 such searches in the production data of 2026-10-07
"""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import Product, RawSignal
from app.query_relevance import parse_rising_query, shares_a_word, stem, stemmed_words

router = APIRouter(prefix="/discovery", tags=["discovery"])

WINDOW_DAYS = 14
PER_PHRASE = 8
FILLER_WORDS = {"best", "the", "and", "for", "with", "how", "what", "near", "top"}  # not worth showing as "what is new"
RISING_TEXT = "%is a rising search query related to%"


class RisingSearch(BaseModel):
    query: str
    growth_pct: int
    first_seen: date
    days_seen: int
    new_words: list[str]
    in_catalogue: bool
    shares_words: bool


class DiscoveryPhrase(BaseModel):
    phrase: str
    kind: str  # product (the client sells it) | idea (a market idea for their industries)
    products: list[str]
    searches: list[RisingSearch]


class DiscoveryOut(BaseModel):
    since: date
    tracked: int  # phrases looked at, including those with nothing rising yet
    phrases: list[DiscoveryPhrase]


@router.get("", response_model=DiscoveryOut)
async def discovery(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DiscoveryOut:
    """Rising searches of the last 14 days under each of the client's phrases, newest growth first."""
    return await discovery_for_client(db)


async def discovery_for_client(db: AsyncSession) -> DiscoveryOut:
    """The same for any session with the tenant already set (the weekly digest uses it too)."""
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    phrases: dict[str, dict] = {}
    own_words: dict[str, set[str]] = defaultdict(set)  # phrase -> words of the client's products under it
    for p in sorted(products, key=lambda p: p.status != "active"):  # own products first, so a shared phrase counts as theirs
        keyword = search_keyword(p)
        if not keyword:
            continue
        entry = phrases.setdefault(keyword, {"kind": "product" if p.status == "active" else "idea", "products": []})
        entry["products"].append(p.name)
        if p.status == "active":
            own_words[keyword] |= stemmed_words(f"{p.name} {p.description or ''}")

    since = datetime.now(timezone.utc) - timedelta(days=WINDOW_DAYS)
    seen_on = func.date(func.coalesce(RawSignal.observed_at, RawSignal.ingested_at))
    rows = (
        await db.execute(
            select(RawSignal.query, RawSignal.raw_text, seen_on).where(
                RawSignal.source == "google_trends",
                RawSignal.is_spam.is_(False),
                RawSignal.query.in_(phrases),
                RawSignal.raw_text.like(RISING_TEXT),
                func.coalesce(RawSignal.observed_at, RawSignal.ingested_at) >= since,
            )
        )
    ).all()

    growth_by_day: dict[tuple[str, str], dict[date, int]] = defaultdict(dict)  # (phrase, search) -> day -> growth
    for phrase, text, day in rows:
        parsed = parse_rising_query(text)
        if parsed and parsed[1] == phrase:
            growth_by_day[(phrase, parsed[0])][day] = parsed[2]

    found: dict[str, list[RisingSearch]] = defaultdict(list)
    for (phrase, query), days in growth_by_day.items():
        in_phrase = stemmed_words(phrase)
        new_words = [  # as typed, in the order typed
            w for w in dict.fromkeys(re.findall(r"[a-z0-9]+", query.lower()))
            if len(w) >= 3 and stem(w) not in in_phrase and w not in FILLER_WORDS
        ]
        found[phrase].append(
            RisingSearch(
                query=query, growth_pct=days[max(days)], first_seen=min(days), days_seen=len(days), new_words=new_words,
                in_catalogue=bool(new_words) and all(stem(w) in own_words[phrase] for w in new_words),
                shares_words=shares_a_word(query, phrase),
            )
        )
    out = [
        DiscoveryPhrase(
            phrase=phrase, kind=phrases[phrase]["kind"], products=sorted(set(phrases[phrase]["products"])),
            searches=sorted(searches, key=lambda s: (-s.growth_pct, s.query))[:PER_PHRASE],
        )
        for phrase, searches in found.items()
    ]
    out.sort(key=lambda d: (d.kind != "product", -d.searches[0].growth_pct, d.phrase))
    return DiscoveryOut(since=since.date(), tracked=len(phrases), phrases=out)
