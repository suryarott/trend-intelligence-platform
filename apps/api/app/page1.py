"""Amazon page 1: why a client's listing is not on page 1 for a phrase, and what to change (docs/SEO_RANK_PLAN.md, part A).

Free: read only from the Amazon search results already saved for the client's phrases (amazon_listing_snapshots, organic places, and
amazon_sponsored_snapshots). The client's listing is compared with the organic page-1 listings of the newest read of the phrase.

Amazon's ranking is not public, so nothing here says "do this and you will rank". Each check says what page 1 shares and where the
client's listing stands. A check is left out (never guessed) when the client's own figure is unknown, or when page 1 itself is too mixed
to say anything (a price spread wider than MIXED_PRICE_SPREAD). The readiness score is a weighted share of the checks that could be made,
with its parts always shown, and no score at all with fewer than MIN_CHECKS checks.
"""

from __future__ import annotations

from datetime import date
from statistics import median

from pydantic import BaseModel
from sqlalchemy import func, select

from app.listing_keywords import KeywordGap, keyword_gaps, read_since, related_searches, searched_keywords
from app.models import AmazonListingSnapshot, AmazonSponsoredSnapshot
from app.rank_tracking import PAGE1

MIXED_PRICE_SPREAD = 3.0  # page 1's dearest / cheapest listing above this: too mixed for a price action
PRICE_ABOVE = 0.15  # more than 15% above page 1's median price counts as dear
RATING_BELOW = 0.1  # stars under page 1's median rating that still count as level
TITLE_TERM_SHARE = 5  # a term used by at least this many of the top 10 titles is one page 1 shares
OFFER_SHARE = 0.3  # page 1 "runs deals" when at least this share shows a coupon or deal
ADS_HEAVY = 6  # sponsored slots on the page that make a phrase ad-heavy
MIN_CHECKS = 2
WEIGHTS = {"title": 40, "rating": 20, "reviews": 20, "price": 20}  # the title is the one input the client fully controls
TITLE_ACTIONS = 3
S = AmazonListingSnapshot
PLACE = func.coalesce(S.organic_rank, S.rank)


class Row(BaseModel):
    asin: str
    rank: int | None = None
    title: str | None = None
    price: float | None = None
    rating: float | None = None
    reviews: int | None = None
    bought_past_month: int | None = None
    best_seller: bool = False
    amazon_choice: bool = False
    offers: bool = False


class Check(BaseModel):
    key: str  # title | price | rating | reviews
    label: str
    yours: float | None
    page1: float | None  # the page-1 figure it is compared with (median, quarter or count)
    met: bool
    weight: int
    action: str | None  # what to change, when not met


class Page1Report(BaseModel):
    phrase: str
    captured_on: date | None  # the read compared with; None: the phrase has not been read yet
    rank: int | None  # the listing's organic place on that read; None: not in the results read
    depth: int | None
    on_page1: bool
    page1_listings: int
    score: int | None  # 0-100, None with fewer than MIN_CHECKS checks
    checks: list[Check]
    title_gaps: list[KeywordGap]
    context: list[str]  # facts with no score: sales, badges, deals, ads
    note: str | None = None


def _pct(value: float) -> str:
    return f"{round(value * 100)}%"


def _quarter(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 4]


def title_actions(gaps: list[KeywordGap]) -> list[KeywordGap]:
    """The terms page 1's titles share that the client's title lacks, each missing word once: the most used first, and of those the
    longest ("non slip" before "non" and "slip")."""
    shared = sorted((g for g in gaps if "top_listings" in g.sources and (g.in_top_listings or 0) >= TITLE_TERM_SHARE),
                    key=lambda g: (-(g.in_top_listings or 0), -len(g.missing), g.term))
    picked, covered = [], set()
    for g in shared:
        if not set(g.missing) <= covered:
            picked.append(g)
            covered |= set(g.missing)
    return picked


def benchmark(phrase: str, captured_on: date | None, own: Row | None, rank: int | None, depth: int | None, page1: list[Row],
              gaps: list[KeywordGap], sponsored: int) -> Page1Report:
    """The report for one phrase. `page1` = the organic page-1 listings (the client's own excluded), `gaps` = keyword_gaps() of the
    client's title against the top titles, `sponsored` = ad slots on the same read."""
    on_page1 = rank is not None and rank <= PAGE1
    checks: list[Check] = []
    if own and own.title:
        shared = title_actions(gaps)
        checks.append(Check(
            key="title", label="Search words in the title", yours=None, page1=float(len(shared)), met=not shared, weight=WEIGHTS["title"],
            action="; ".join(f"Add “{' '.join(g.missing)}” to the title: {g.in_top_listings} of the top 10 titles use “{g.term}”"
                             for g in shared[:TITLE_ACTIONS]) or None,
        ))
    prices = [r.price for r in page1 if r.price]
    if own and own.price and len(prices) >= 3 and max(prices) / min(prices) <= MIXED_PRICE_SPREAD:
        mid = median(prices)
        over = own.price / mid - 1
        checks.append(Check(key="price", label="Price", yours=own.price, page1=round(mid, 2), met=over <= PRICE_ABOVE, weight=WEIGHTS["price"],
                            action=f"Your price is {_pct(over)} above page 1's median ({mid:.2f})." if over > PRICE_ABOVE else None))
    ratings = [r.rating for r in page1 if r.rating]
    if own and own.rating and len(ratings) >= 3:
        mid = median(ratings)
        level = own.rating >= mid - RATING_BELOW
        checks.append(Check(key="rating", label="Rating", yours=own.rating, page1=round(mid, 1), met=level, weight=WEIGHTS["rating"],
                            action=None if level else f"Page 1's median rating is {mid:.1f}; yours is {own.rating:.1f}. "
                                                      "Fix what buyers complain about most (see What buyers say on the Discover page)."))
    reviews = [float(r.reviews) for r in page1 if r.reviews is not None]
    if own and own.reviews is not None and len(reviews) >= 3:
        low = _quarter(reviews)
        checks.append(Check(key="reviews", label="Reviews", yours=float(own.reviews), page1=low, met=own.reviews >= low, weight=WEIGHTS["reviews"],
                            action=None if own.reviews >= low else f"A quarter of page 1 has {int(low)} reviews or fewer; you have {own.reviews}. "
                                                                   "Ask buyers with Amazon's Request a Review button."))
    possible = sum(c.weight for c in checks)
    score = round(100 * sum(c.weight for c in checks if c.met) / possible) if len(checks) >= MIN_CHECKS and possible else None

    context = []
    sold = [r.bought_past_month for r in page1 if r.bought_past_month]
    if sold:
        mine = f"; yours {own.bought_past_month}+" if own and own.bought_past_month else ""
        context.append(f"Page 1's median sells {int(median(sold))}+ a month (Amazon's rounded figure{mine}).")
    badges = sum(1 for r in page1 if r.best_seller or r.amazon_choice)
    if badges:
        context.append(f"{badges} of {len(page1)} page-1 listings carry a Best Seller or Amazon's Choice badge.")
    if page1 and sum(r.offers for r in page1) / len(page1) >= OFFER_SHARE and not (own and own.offers):
        context.append(f"{sum(r.offers for r in page1)} of {len(page1)} page-1 listings show a coupon or deal; yours shows none.")
    if sponsored >= ADS_HEAVY:
        context.append(f"{sponsored} sponsored slots on this search: page 1 here likely needs ads (Sponsored Products) as well as SEO.")

    note = None
    if captured_on is None:
        note = "This phrase has not been read yet."
    elif own is None:
        note = "Your listing was not seen in any saved Amazon search, so only page 1 itself is shown. Check its ASIN on the product."
    return Page1Report(phrase=phrase, captured_on=captured_on, rank=rank, depth=depth, on_page1=on_page1, page1_listings=len(page1),
                       score=score, checks=checks, title_gaps=gaps, context=context, note=note)


def _row(s: AmazonListingSnapshot, rank: int | None = None) -> Row:
    return Row(asin=s.asin, rank=rank, title=s.title, price=float(s.price) if s.price is not None else None,
               rating=float(s.rating) if s.rating is not None else None, reviews=s.reviews, bought_past_month=s.bought_past_month,
               best_seller=bool(s.best_seller), amazon_choice=bool(s.amazon_choice), offers=bool(s.special_offers))


async def report(db, phrase: str, asin: str | None, description: str, after: date | None = None, today: date | None = None) -> Page1Report:
    """The page-1 report for the client's listing `asin` under `phrase`, from the newest read (after `after`: see app/rank_tracking.py)."""
    since = read_since(today, after)
    newest = await db.scalar(select(func.max(S.captured_on)).where(S.phrase == phrase, S.captured_on >= since))
    if newest is None:
        return benchmark(phrase, None, None, None, None, [], [], 0)
    read = (await db.execute(select(S, PLACE).where(S.phrase == phrase, S.captured_on == newest).order_by(PLACE))).all()
    depth = max((place for _, place in read if place is not None), default=None)
    rank = next((place for s, place in read if s.asin == asin), None) if asin else None
    page1 = [_row(s, place) for s, place in read if place is not None and place <= PAGE1 and s.asin != asin]
    own_snap = next((s for s, _ in read if s.asin == asin), None) if asin else None
    if asin and own_snap is None:  # not in this read: the listing as Amazon last showed it in any saved search
        own_snap = (await db.execute(select(S).where(S.asin == asin, S.captured_on >= read_since(today)).order_by(S.captured_on.desc()).limit(1))).scalar()
    own = _row(own_snap, rank) if own_snap else None
    titles = [r.title for r in sorted(page1, key=lambda r: r.rank or 0) if r.title][:10]
    gaps, _ = keyword_gaps(own.title or "", description, titles, await searched_keywords(db, phrase, after, today),
                           await related_searches(db, phrase, after, today)) if own and own.title else ([], [])
    sponsored = await db.scalar(select(func.count()).select_from(AmazonSponsoredSnapshot)
                                .where(AmazonSponsoredSnapshot.phrase == phrase, AmazonSponsoredSnapshot.captured_on == newest)) or 0
    return benchmark(phrase, newest, own, rank, depth, page1, gaps, sponsored)
