"""Products with upside in the client's industries: market products (not only the client's catalogue) ranked by a 0-100 score made of
three equal parts, each a percentile within this client's candidates, each shown with what it rests on.

  sales speed  Amazon's rounded "bought in the past month", its change since a snapshot 5+ days older, reviews gained a day, and the
               product's Best Sellers chart rank and how many places it climbed (amazon_listing_snapshots, amazon_bestseller_snapshots)
  virality     weekly growth in posts under the product phrase's hashtags (TikTok, Instagram), views a day of its newest videos
               (insights.social_readings), and how many tracked e-commerce creators posted about the phrase in the last 14 days
               (tracked_creators, apps/ingestion-engine app/connectors/creator_tracking.py)
  returns      estimated monthly upside: (price - Amazon referral fee - fulfilment fee - supplier cost) x bought in the past month

Candidates: the Best Sellers charts of the industries the client chose, and the Amazon listings found for their industries' market ideas.
A part with no data counts as average (50, MISSING_PART) and the item says how many parts rest on data: left out of the mean, a chart #1
with no sales or social numbers scored 97 on its rank alone and topped products with all three parts; counted as zero it would sink
for lack of data we did not collect.

Estimates, all shown on the card: referral fee 15% (Amazon's rate for most categories), fulfilment fee by price band (the real fee depends on
size and weight, which we do not have), supplier cost 30% of the price unless the client typed theirs. "Bought in the past month" is rounded
by Amazon ("1K+"), so the monthly upside is a rough figure. The weights are a choice (equal thirds, the owner's), not a measurement: the score
is labelled "not yet checked" until 30+ weekly picks (upside_picks) have been compared with what happened 28 days later.
"""

from __future__ import annotations

import re
import statistics
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel
from sqlalchemy import or_, select

from app.bestsellers import charts_for
from app.insights import social_readings
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import AmazonListingSnapshot, Organization, Product, RawSignal, UpsideCost

REFERRAL_FEE = 0.15
DEFAULT_COST_SHARE = 0.30
FULFILMENT_BANDS = ((10.0, 3.50), (20.0, 4.50), (50.0, 5.50))  # (price below, estimated fee) for a standard-size item
FULFILMENT_ABOVE = 7.50
SNAPSHOT_DAYS = 21  # listings read back
MIN_GAP_DAYS = 5  # the earlier snapshot must be this much older to measure a change
LIST_SIZE = 30
CREATOR_DAYS = 14  # tracked creators' posts counted
CREATOR_TRACKING = "creator-tracking%"  # their query_set_version
MISSING_PART = 50  # a part with no data counts as average


def fulfilment_fee(price: float) -> float:
    return next((fee for below, fee in FULFILMENT_BANDS if price < below), FULFILMENT_ABOVE)


def unit_margin(price: float, supplier_cost: float) -> float:
    return round(price - price * REFERRAL_FEE - fulfilment_fee(price) - supplier_cost, 2)


def percentiles(values: dict[str, float | None]) -> dict[str, float]:
    """{key: percentile 0-100} of the known values (ties share the middle of their run); unknown values get none."""
    known = {k: v for k, v in values.items() if v is not None}
    ordered = sorted(known.values())
    out = {}
    for key, value in known.items():
        below, equal = bisect_left(ordered, value), bisect_right(ordered, value) - bisect_left(ordered, value)
        out[key] = 100 * (below + equal / 2) / len(ordered)
    return out


def mentions(phrase: str, posts: list[tuple[str, str]]) -> list[str]:
    """The creators (handles) with a post containing every word of the phrase. `posts`: [(handle, text)]."""
    words = set(re.findall(r"[a-z0-9]+", phrase.lower()))
    return sorted({handle for handle, text in posts if words and words <= set(re.findall(r"[a-z0-9]+", text.lower()))})


def _mean(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return statistics.fmean(known) if known else None


class UpsideItem(BaseModel):
    asin: str
    title: str
    url: str
    price: float | None
    chart: str | None  # the Best Sellers chart it is on (its best place)
    chart_rank: int | None
    chart_change: int | None  # places climbed since the chart's previous snapshot
    new_on_chart: bool
    phrase: str | None  # the market idea it was found under
    bought_past_month: int | None  # Amazon's rounded figure
    bought_before: int | None  # the same figure at least 5 days earlier
    reviews: int | None
    reviews_per_day: float | None
    social_growth_pct: dict[str, float]
    views_per_day: float | None
    creator_mentions: int | None  # tracked creators who posted about its phrase in the last 14 days; None = no phrase or no tracking yet
    mentioned_by: list[str]  # their handles (up to 5)
    supplier_cost: float | None
    cost_is_default: bool  # 30% of the price, the client has not typed one
    referral_fee: float | None
    fulfilment_fee: float | None
    unit_margin: float | None
    monthly_upside: float | None
    sales_speed: int | None  # 0-100 percentile among this client's candidates; None = no data for this part
    virality: int | None
    returns: int | None
    score: int
    parts_used: int


class UpsideOut(BaseModel):
    industries: list[str]
    candidates: int
    items: list[UpsideItem]


def _base(asin: str, title: str | None, price) -> dict:
    return {"asin": asin, "title": title or "Untitled Amazon listing", "price": None if price is None else float(price), "chart": None,
            "chart_rank": None, "chart_change": None, "new_on_chart": False, "phrase": None, "bought_past_month": None, "bought_before": None,
            "reviews": None, "reviews_per_day": None}


async def build_upside(db, org: Organization, today: date | None = None) -> UpsideOut:
    """The client's upside list. The tenant must already be set on `db`."""
    today = today or datetime.now(timezone.utc).date()
    industries = list(org.industries or [])
    products = (await db.execute(select(Product).where(Product.status.in_(("active", WATCH_STATUS))))).scalars().all()
    own = {search_keyword(p) for p in products if p.status == "active"}
    ideas = {k for p in products if p.status == WATCH_STATUS and (k := search_keyword(p)) and k not in own}

    cands: dict[str, dict] = {}
    for chart in (await charts_for(db, industries)) if industries else []:
        for item in chart.items:
            c = cands.setdefault(item.asin, _base(item.asin, item.title, item.price))
            if c["chart_rank"] is None or item.rank < c["chart_rank"]:
                c.update(chart=chart.label, chart_rank=item.rank, chart_change=item.change, new_on_chart=item.new_on_chart)
            if item.reviews is not None:
                c["reviews"] = item.reviews

    snap = AmazonListingSnapshot
    conditions = [snap.phrase.in_(ideas)] if ideas else []
    if cands:
        conditions.append(snap.asin.in_(list(cands)))
    rows = (await db.execute(select(snap).where(snap.captured_on >= today - timedelta(days=SNAPSHOT_DAYS), or_(*conditions)))).scalars().all() if conditions else []
    by_asin: dict[str, list] = {}
    for r in rows:
        by_asin.setdefault(r.asin, []).append(r)
    for asin, listing in by_asin.items():
        newest_day = max(r.captured_on for r in listing)
        newest = min((r for r in listing if r.captured_on == newest_day), key=lambda r: (r.phrase not in ideas, r.rank or 999))
        earlier = [r for r in listing if (newest_day - r.captured_on).days >= MIN_GAP_DAYS]
        if asin not in cands and not any(r.phrase in ideas for r in listing):
            continue
        c = cands.setdefault(asin, _base(asin, newest.title, newest.price))
        if c["price"] is None and newest.price is not None:
            c["price"] = float(newest.price)
        c["phrase"] = next((r.phrase for r in sorted(listing, key=lambda r: r.captured_on, reverse=True) if r.phrase in ideas), None)
        c["bought_past_month"] = newest.bought_past_month
        if newest.reviews is not None:
            c["reviews"] = newest.reviews
        if earlier:
            before = max(earlier, key=lambda r: r.captured_on)
            c["bought_before"] = before.bought_past_month
            if newest.reviews is not None and before.reviews is not None:
                c["reviews_per_day"] = round((newest.reviews - before.reviews) / (newest_day - before.captured_on).days, 1)

    socials = await social_readings(db, sorted({c["phrase"] for c in cands.values() if c["phrase"]}), datetime.now(timezone.utc))
    creator_posts = [(handle, text or "") for handle, text in (await db.execute(
        select(RawSignal.query, RawSignal.raw_text).where(
            RawSignal.query_set_version.like(CREATOR_TRACKING), RawSignal.ingested_at >= datetime.now(timezone.utc) - timedelta(days=CREATOR_DAYS))
    )).all()]
    costs = {r.asin: float(r.supplier_cost) for r in (await db.execute(select(UpsideCost))).scalars().all()}

    signals: dict[str, dict[str, float | None]] = {}
    for asin, c in cands.items():
        reading = socials.get(c["phrase"]) if c["phrase"] else None
        c["social_growth_pct"] = reading["momentum"]["growth_pct"] if reading else {}
        c["views_per_day"] = reading["reach"]["views_per_day"] if reading else None
        by = mentions(c["phrase"], creator_posts) if c["phrase"] and creator_posts else None
        c["creator_mentions"], c["mentioned_by"] = (None, []) if by is None else (len(by), by[:5])
        price = c["price"]
        cost = costs.get(asin, round(price * DEFAULT_COST_SHARE, 2) if price is not None else None)
        margin = unit_margin(price, cost) if price is not None else None
        c.update(
            supplier_cost=cost, cost_is_default=asin not in costs, referral_fee=round(price * REFERRAL_FEE, 2) if price is not None else None,
            fulfilment_fee=fulfilment_fee(price) if price is not None else None, unit_margin=margin,
            monthly_upside=round(margin * c["bought_past_month"], 2) if margin is not None and c["bought_past_month"] else None,
        )
        bought, before = c["bought_past_month"], c["bought_before"]
        signals[asin] = {
            "bought": bought, "sales_growth": bought / before - 1 if bought is not None and before else None,
            "reviews_per_day": c["reviews_per_day"], "chart_place": -c["chart_rank"] if c["chart_rank"] else None, "chart_climb": c["chart_change"],
            "hashtag_growth": max(c["social_growth_pct"].values(), default=None), "views_per_day": c["views_per_day"],
            "creator_mentions": c["creator_mentions"],
            "upside": c["monthly_upside"],
        }
    ranks = {name: percentiles({a: s[name] for a, s in signals.items()}) for name in next(iter(signals.values()), {})}

    items = []
    for asin, c in cands.items():
        def part(*names):
            value = _mean([ranks[n].get(asin) for n in names])
            return None if value is None else round(value)

        sales, virality, returns = part("bought", "sales_growth", "reviews_per_day", "chart_place", "chart_climb"), part("hashtag_growth", "views_per_day", "creator_mentions"), part("upside")
        parts = [p for p in (sales, virality, returns) if p is not None]
        if not parts:
            continue
        score = round(statistics.fmean(MISSING_PART if p is None else p for p in (sales, virality, returns)))
        items.append(UpsideItem(**c, url=f"https://www.amazon.com/dp/{asin}", sales_speed=sales, virality=virality, returns=returns,
                                score=score, parts_used=len(parts)))
    items.sort(key=lambda i: (-i.score, -i.parts_used, -(i.sales_speed or 0), i.asin))
    # Colour and size variants of one product are separate listings that share the parent's reviews: keep the best-scoring one.
    # ponytail: same review count + same first four title words; a real parent-ASIN lookup if variants still slip through.
    seen, unique = set(), []
    for item in items:
        family = (item.reviews, " ".join(item.title.lower().split()[:4])) if item.reviews else (item.asin,)
        if family not in seen:
            seen.add(family)
            unique.append(item)
    return UpsideOut(industries=industries, candidates=len(unique), items=unique[:LIST_SIZE])
