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

Per phrase, `fast_sellers`: Amazon US listings that sell at least as much as the typical listing of the same search but have the fewest
reviews for it (app/fast_sellers.py), from the engine's newest snapshot of the phrase (app/connectors/amazon_products.py in the ingestion
engine), with Amazon's rounded sales figure from a snapshot at least 5 days earlier when there is one. Public marketplace data, the same
for every client, read only for the client's own phrases.

Per phrase, `buyers`: what the reviews of the phrase's best-selling Amazon listing say (app/sentiment.py, counted by app/tasks/sentiment.py from
the reviews the engine queues once an admin switches `amazon_reviews` on), and `amazon_rating`, the review-weighted star average of the
listings in the newest snapshot, which needs no extra purchase. Both describe "this kind of product", never the client's own product.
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
from app.fast_sellers import pick_fast_sellers
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, PhraseSentiment, Product, RawSignal
from app.query_relevance import parse_rising_query, shares_a_word, stem, stemmed_words
from app.sentiment import reading

router = APIRouter(prefix="/discovery", tags=["discovery"])

WINDOW_DAYS = 14
PER_PHRASE = 8
SNAPSHOT_DAYS = 21  # snapshots read back: enough for the newest and one at least 5 days older
MIN_GAP_DAYS = 5  # the earlier snapshot must be this much older for "was N a week ago" to mean something
SENTIMENT_DAYS = 90  # a buyer reading older than this is not shown
FILLER_WORDS = {"best", "the", "and", "for", "with", "how", "what", "near", "top"}  # not worth showing as "what is new"
RISING_TEXT = "%is a rising search query related to%"


class RisingSearch(BaseModel):
    query: str
    growth_pct: int
    days_seen: int
    new_words: list[str]
    in_catalogue: bool
    shares_words: bool


class FastSeller(BaseModel):
    asin: str
    title: str
    price: float | None
    reviews: int
    bought_past_month: int  # Amazon's own figure, rounded
    bought_before: int | None  # the same listing's figure at least 5 days earlier, if we have it
    url: str


class Buyers(BaseModel):
    reading: str  # Mostly positive | Mixed | Mostly negative | Not enough reviews yet
    reviews_read: int  # reviews about the product that were counted
    positive_pct: int | None  # None under 30 reviews
    negative_pct: int | None
    recent_stars: float | None  # the average stars of those recent reviews: often far from the listing's overall rating
    praise: list[str]
    complaints: list[str]
    measured_on: date
    url: str  # the listing whose reviews were read


class DiscoveryPhrase(BaseModel):
    phrase: str
    kind: str  # product (the client sells it) | idea (a market idea for their industries)
    products: list[str]
    searches: list[RisingSearch]
    fast_sellers: list[FastSeller]
    amazon_checked: date | None  # the day of the Amazon snapshot the fast sellers come from
    amazon_rating: float | None = None  # review-weighted stars of the listings in that snapshot
    buyers: Buyers | None = None


class DiscoveryOut(BaseModel):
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
                query=query, growth_pct=days[max(days)], days_seen=len(days), new_words=new_words,
                in_catalogue=bool(new_words) and all(stem(w) in own_words[phrase] for w in new_words),
                shares_words=shares_a_word(query, phrase),
            )
        )
    snapshots = await _snapshots(db, list(phrases))
    amazon = _fast_sellers(snapshots)
    ratings = _listing_ratings(snapshots)
    buyers = await _buyers(db, list(phrases))
    out = [
        DiscoveryPhrase(
            phrase=phrase, kind=phrases[phrase]["kind"], products=sorted(set(phrases[phrase]["products"])),
            searches=sorted(found.get(phrase, []), key=lambda s: (-s.growth_pct, s.query))[:PER_PHRASE],
            fast_sellers=amazon[phrase][1] if phrase in amazon else [], amazon_checked=amazon[phrase][0] if phrase in amazon else None,
            amazon_rating=ratings.get(phrase), buyers=buyers.get(phrase),
        )
        for phrase in phrases
        if found.get(phrase) or amazon.get(phrase, (None, []))[1] or phrase in buyers
    ]
    out.sort(key=lambda d: (d.kind != "product", -max((s.growth_pct for s in d.searches), default=0), d.phrase))
    return DiscoveryOut(tracked=len(phrases), phrases=out)


async def _snapshots(db: AsyncSession, phrases: list[str]) -> dict[str, dict[date, list]]:
    """{phrase: {day: its Amazon listings}} for the last SNAPSHOT_DAYS days."""
    snap = AmazonListingSnapshot
    rows = (await db.execute(select(snap).where(snap.phrase.in_(phrases), snap.captured_on >= date.today() - timedelta(days=SNAPSHOT_DAYS)))).scalars().all()
    by_phrase: dict[str, dict[date, list]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_phrase[r.phrase][r.captured_on].append(r)
    return by_phrase


def _listing_ratings(by_phrase: dict[str, dict[date, list]]) -> dict[str, float]:
    """{phrase: stars averaged over the listings of its newest snapshot, weighted by each listing's review count}."""
    out: dict[str, float] = {}
    for phrase, days in by_phrase.items():
        rated = [(float(r.rating), r.reviews) for r in days[max(days)] if r.rating is not None and r.reviews]
        if rated:
            out[phrase] = round(sum(stars * n for stars, n in rated) / sum(n for _, n in rated), 1)
    return out


async def _buyers(db: AsyncSession, phrases: list[str]) -> dict[str, Buyers]:
    """{phrase: what its newest buyer reading says} for the phrases that have one from the last SENTIMENT_DAYS days."""
    rows = (
        await db.execute(
            select(PhraseSentiment).where(PhraseSentiment.phrase.in_(phrases), PhraseSentiment.measured_on >= date.today() - timedelta(days=SENTIMENT_DAYS))
        )
    ).scalars().all()
    newest: dict[str, PhraseSentiment] = {}
    for r in sorted(rows, key=lambda r: r.measured_on):
        newest[r.phrase] = r
    out: dict[str, Buyers] = {}
    for phrase, r in newest.items():
        words, positive_pct, negative_pct = reading(r.positive, r.negative, r.neutral)
        out[phrase] = Buyers(
            reading=words, reviews_read=r.positive + r.negative + r.neutral, positive_pct=positive_pct, negative_pct=negative_pct,
            recent_stars=None if r.avg_stars is None else float(r.avg_stars),
            praise=list(r.praise or []), complaints=list(r.complaints or []), measured_on=r.measured_on, url=f"https://www.amazon.com/dp/{r.asin}",
        )
    return out


def _fast_sellers(by_phrase: dict[str, dict[date, list]]) -> dict[str, tuple[date, list[FastSeller]]]:
    """{phrase: (day of its newest snapshot, its fast sellers)} for the phrases whose newest snapshot has any."""
    out: dict[str, tuple[date, list[FastSeller]]] = {}
    for phrase, days in by_phrase.items():
        newest = max(days)
        earlier = [d for d in days if (newest - d).days >= MIN_GAP_DAYS]
        previous = {r.asin: r.bought_past_month for r in days[max(earlier)]} if earlier else {}
        picked = pick_fast_sellers(
            [{"asin": r.asin, "title": r.title or "", "price": None if r.price is None else float(r.price), "reviews": r.reviews, "bought": r.bought_past_month} for r in days[newest]],
            previous,
        )
        if picked:
            out[phrase] = (newest, [
                FastSeller(asin=p["asin"], title=p["title"], price=p["price"], reviews=p["reviews"], bought_past_month=p["bought"],
                           bought_before=p["bought_before"], url=f"https://www.amazon.com/dp/{p['asin']}")
                for p in picked
            ])
    return out
