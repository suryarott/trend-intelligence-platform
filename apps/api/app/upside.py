"""Products with upside in the client's industries: market products (not only the client's catalogue) ranked by a 0-100 score made of
two equal parts, sales speed and virality, each a percentile, each shown with what it rests on. Estimated returns are worked out and
shown beside the score but are not part of it (owner, 2026-10-14).

  sales speed  Amazon's rounded "bought in the past month", its change since a snapshot 5+ days older, reviews gained a day, and the
               product's Best Sellers chart rank and how many places it climbed (amazon_listing_snapshots; the charts from app/bestsellers.py, both markets)
  virality     the trend-strength formula for the product's phrase (app/phrase_virality.py, stored daily in phrase_virality):
               velocity 30%, persistence 20%, source confirmation 20%, commercial intent 15%, novelty 10%, volatility -15%. It is a
               0-100 score on its own, not a rank. Hashtag growth, video views a day and tracked creators' posts are shown beside it as
               evidence. A chart product has no search phrase: it borrows the longest of the client's phrases whose every word is in its
               title ("... Clumping Clay Cat Litter" -> "cat litter"), shown as `social_phrase`
  returns      estimated monthly upside: (price - Amazon referral fee - fulfilment fee - supplier cost) x bought in the past month

Candidates: the Best Sellers charts of the industries the client chose, the Amazon listings found for their industries' market ideas, and
the other marketplaces of the server's market whose search or list pages carry those ideas (app/marketplace_candidates.py: Walmart, eBay,
Etsy, Wayfair in the US; Flipkart, Ajio, Nykaa, Croma and the Amazon.in charts in India). Only Amazon shows monthly sales, so the others
rest on list place, places climbed and ratings gained a day. [ASSUMPTION] their est. returns use the same Amazon fee estimate: each
marketplace's own commission is not modelled yet.
A part with no data counts as average (50, MISSING_PART) and the item says how many parts rest on data: left out of the mean, a chart #1
with no sales or social numbers scored 97 on its rank alone and topped products with all three parts; counted as zero it would sink
for lack of data we did not collect.

Estimates, all shown on the card: referral fee 15% (Amazon's rate for most categories), fulfilment fee by price band (the real fee depends on
size and weight, which we do not have), supplier cost 30% of the price. "Bought in the past month" is rounded
by Amazon ("1K+"), so the monthly upside is a rough figure. The weights are a choice (equal halves, the owner's), not a measurement: the score
is labelled "not yet checked" until 30+ weekly picks (upside_picks) have been compared with what happened 28 days later.

Lifecycle stage (lifecycle()): New (newly in the search results or on the chart), Rising, Peaking (rising last week, flat now), Fading,
Steady, or "Not enough data" - from the same measurements, thresholds in RISING/FADING. The 28-day check (outcome(), app/tasks/upside_picks.py
check_upside_picks) compares each week's picks with Amazon 28+ days later: rose, held, fell, gone (off the chart), or no_data.

Ad pressure (app/ad_pressure.py): the sponsored share of the newest Amazon search for the item's phrase, shown on the card, not scored.
Meta ads (app/meta_ads.py): the brands running Facebook and Instagram ads for the item's phrase in the market, shown, not scored.
"""

from __future__ import annotations

import re
import statistics
from bisect import bisect_left, bisect_right
from datetime import date, datetime, timedelta, timezone

from pydantic import BaseModel
from sqlalchemy import or_, select

from app import marketplace_candidates
from app.ad_pressure import AdPressure, amazon_ad_pressure, listing_ad_pressure
from app.bestsellers import amazon_url, charts_for
from app.config import settings
from app.insights import social_readings
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.meta_ads import MetaAds, meta_ads
from app.models import AmazonListingSnapshot, MarketProductPhrase, Organization, PhraseVirality, Product, RawSignal, ScoringRule, UpsidePick

REFERRAL_FEE = 0.15
DEFAULT_COST_SHARE = 0.30
# (price below, estimated fee) for a standard-size item of about 500 g, in the market's currency: the prices are the server's market's
# Amazon. Until 2026-11-19 India used the US dollar bands on rupee prices: a Rs 499 item paid a "7.50" fee, so margins were overstated.
# [ASSUMPTION] India: Amazon.in FBA weight handling plus closing fee, rounded; the owner to check against the current fee card.
FULFILMENT_BANDS = {
    "US": ((10.0, 3.50), (20.0, 4.50), (50.0, 5.50), (float("inf"), 7.50)),
    "IN": ((300.0, 60.0), (500.0, 70.0), (1000.0, 85.0), (float("inf"), 110.0)),
}
SNAPSHOT_DAYS = 21  # listings read back
MIN_GAP_DAYS = 5  # the earlier snapshot must be this much older to measure a change
LIST_SIZE = 30
CREATOR_DAYS = 14  # tracked creators' posts counted
CREATOR_TRACKING = "creator-tracking%"  # their query_set_version
MISSING_PART = 50  # a part with no data counts as average
RISING, FADING = 0.20, -0.20  # monthly sales up or down this much since 5+ days earlier (also the 28-day check's rose / fell)
CHART_MOVE = 5  # places climbed or dropped on a Best Sellers chart that count as a move
HASHTAG_RISING = 10.0  # weekly % growth in hashtag posts that counts as rising
CHECK_DAYS = 28
MIN_CHECKED = 30  # checked picks before the score stops being "not yet checked"
PARTS = {  # part -> the measurements it averages (each a percentile among the client's candidates)
    "sales_speed": ("bought", "sales_growth", "reviews_per_day", "chart_place", "chart_climb"),
    "virality": ("velocity", "persistence", "source_confirmation", "commercial_intent", "novelty", "volatility_penalty"),  # the formula's inputs
    "returns": ("upside",),
}


def fulfilment_fee(price: float, market: str | None = None) -> float:
    return next(fee for below, fee in FULFILMENT_BANDS[market or settings.market] if price < below)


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


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def phrase_in_title(title: str, phrases: set[str]) -> str | None:
    """The longest phrase whose every word is in the title (most specific), None when none is."""
    words = _words(title)
    found = [p for p in phrases if _words(p) and _words(p) <= words]
    return max(found, key=lambda p: (len(_words(p)), p)) if found else None


def mentions(phrase: str, posts: list[tuple[str, str]]) -> list[str]:
    """The creators (handles) with a post containing every word of the phrase. `posts`: [(handle, text)]."""
    words = set(re.findall(r"[a-z0-9]+", phrase.lower()))
    return sorted({handle for handle, text in posts if words and words <= set(re.findall(r"[a-z0-9]+", text.lower()))})


def lifecycle(*, sales_growth: float | None, chart_change: int | None, new_on_chart: bool, new_in_search: bool,
              hashtag_growth: float | None, previous_stage: str | None) -> tuple[str, str]:
    """(stage, why) for one product. Measurements win in this order: new, falling, rising, then flat (peaking if it rose last week)."""
    if new_on_chart or new_in_search:
        return "New", "new on the Best Sellers chart" if new_on_chart else "newly in the Amazon search results"
    if (sales_growth is not None and sales_growth <= FADING) or (chart_change is not None and chart_change <= -CHART_MOVE):
        return "Fading", f"monthly sales {sales_growth:+.0%}" if sales_growth is not None and sales_growth <= FADING else f"down {-chart_change} places on the chart"
    if sales_growth is not None and sales_growth >= RISING:
        return "Rising", f"monthly sales {sales_growth:+.0%}"
    if chart_change is not None and chart_change >= CHART_MOVE:
        return "Rising", f"up {chart_change} places on the chart"
    if hashtag_growth is not None and hashtag_growth >= HASHTAG_RISING:
        return "Rising", f"hashtag posts {hashtag_growth:+.1f}% a week"
    if sales_growth is None and chart_change is None:
        return "Not enough data", "one snapshot so far: a stage needs two a week apart"
    if previous_stage == "Rising":
        return "Peaking", "rising last week, flat now"
    return "Steady", "sales and chart place about flat"


def outcome(bought_before: int | None, bought_after: int | None, rank_before: int | None, rank_after: int | None) -> str:
    """What happened to a pick 28+ days later. Sales when both figures exist; else the chart (gone = it was on a chart and no longer is)."""
    if bought_before and bought_after is not None:
        change = round(bought_after / bought_before - 1, 6)  # 1,200 / 1,000 - 1 is 0.19999999999999996 in floating point
        return "rose" if change >= RISING else "fell" if change <= FADING else "held"
    if rank_before is not None:
        if rank_after is None:
            return "gone"
        return "rose" if rank_before - rank_after >= CHART_MOVE else "fell" if rank_after - rank_before >= CHART_MOVE else "held"
    return "no_data"


def _mean(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return statistics.fmean(known) if known else None


class Measurement(BaseModel):
    part: str  # sales_speed | virality | returns
    name: str  # bought, sales_growth, ... (PARTS)
    value: float | None  # the raw measurement; None = no data
    percentile: int | None  # its rank among this client's products, 0-100 (sales speed and returns)
    weight: float | None = None  # its weight in the virality formula (virality inputs, value 0-1)
    basis: str | None = None  # what it was read from (velocity, volatility: a platform's own count)


class UpsideItem(BaseModel):
    asin: str  # the listing's id: an ASIN on Amazon, "<marketplace>:<product id>" elsewhere (marketplace_candidates.key)
    marketplace: str = "amazon"
    title: str
    url: str
    image_url: str | None  # Amazon's image of the listing, when collected
    price: float | None
    chart: str | None  # the Best Sellers chart it is on (its best place)
    chart_rank: int | None
    chart_change: int | None  # places climbed since the chart's previous snapshot
    new_on_chart: bool
    phrase: str | None  # the market idea it was found under
    social_phrase: str | None  # the phrase its virality is read for: `phrase`, or for a chart product the client's phrase its title contains
    bought_past_month: int | None  # Amazon's rounded figure
    bought_before: int | None  # the same figure at least 5 days earlier
    reviews: int | None
    reviews_per_day: float | None
    social_growth_pct: dict[str, float]
    views_per_day: float | None
    creator_mentions: int | None  # tracked creators who posted about its phrase in the last 14 days; None = no phrase or no tracking yet
    mentioned_by: list[str]  # their handles (up to 5)
    supplier_cost: float | None
    referral_fee: float | None
    fulfilment_fee: float | None
    unit_margin: float | None
    monthly_upside: float | None
    sales_speed: int | None  # 0-100 percentile among this client's candidates; None = no data for this part
    virality: int | None
    returns: int | None
    score: int
    parts_used: int  # of the two scored parts (sales speed, virality), how many rest on data
    breakdown: list[Measurement]  # every measurement behind the three parts, so the score can be checked
    stage: str  # New | Rising | Peaking | Steady | Fading | Not enough data (lifecycle())
    stage_reason: str
    ad_pressure: AdPressure | None = None  # sponsored share of its phrase's newest Amazon search: shown, not scored (app/ad_pressure.py)
    meta_ads: MetaAds | None = None  # brands running Meta ads for its phrase now: shown, not scored (app/meta_ads.py)


class Checks(BaseModel):
    """What happened to this client's past picks 28+ days later (upside_picks, check_upside_picks)."""

    checked: int  # picks compared (no_data ones not counted)
    rose: int
    held: int
    fell: int
    gone: int
    top_rose_pct: float | None  # of the checked picks in the top third by score, the share that rose
    bottom_rose_pct: float | None  # the same for the bottom third
    enough: bool  # MIN_CHECKED or more: the score is no longer "not yet checked"


class UpsideOut(BaseModel):
    industries: list[str]
    candidates: int
    items: list[UpsideItem]
    checks: Checks


def _base(asin: str, title: str | None, price, image_url: str | None = None) -> dict:
    return {"asin": asin, "title": title or "Untitled Amazon listing", "price": None if price is None else float(price), "image_url": image_url, "chart": None,
            "chart_rank": None, "chart_change": None, "new_on_chart": False, "new_in_search": False, "phrase": None, "social_phrase": None, "bought_past_month": None, "bought_before": None,
            "reviews": None, "reviews_per_day": None, "marketplace": "amazon", "url": None, "list": None}


def fill_from_marketplace(c: dict, m: dict) -> None:
    """Add to an Amazon candidate what the scraper's read of the same ASIN has and it lacks (a chart place; Amazon.in's charts in India)."""
    if c["chart_rank"] is None and m["chart_rank"] is not None:
        c.update({f: m[f] for f in ("chart", "chart_rank", "chart_change", "new_on_chart", "list")})
    for f in ("phrase", "image_url", "price", "reviews", "reviews_per_day"):
        if c[f] is None:
            c[f] = m[f]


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
            c = cands.setdefault(item.asin, _base(item.asin, item.title, item.price, item.image_url))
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
    phrase_days: dict[str, set[date]] = {}
    for r in rows:
        by_asin.setdefault(r.asin, []).append(r)
        phrase_days.setdefault(r.phrase, set()).add(r.captured_on)
    for asin, listing in by_asin.items():
        newest_day = max(r.captured_on for r in listing)
        newest = min((r for r in listing if r.captured_on == newest_day), key=lambda r: (r.phrase not in ideas, r.rank or 999))
        earlier = [r for r in listing if (newest_day - r.captured_on).days >= MIN_GAP_DAYS]
        if asin not in cands and not any(r.phrase in ideas for r in listing):
            continue
        c = cands.setdefault(asin, _base(asin, newest.title, newest.price))
        if c["price"] is None and newest.price is not None:
            c["price"] = float(newest.price)
        c["image_url"] = c["image_url"] or newest.image_url
        c["phrase"] = next((r.phrase for r in sorted(listing, key=lambda r: r.captured_on, reverse=True) if r.phrase in ideas), None)
        c["bought_past_month"] = newest.bought_past_month
        if newest.reviews is not None:
            c["reviews"] = newest.reviews
        # newly in the search results: its phrase was searched 5+ days earlier and it was not among the results then
        c["new_in_search"] = not earlier and c["phrase"] is not None and any((newest_day - d).days >= MIN_GAP_DAYS for d in phrase_days.get(c["phrase"], ()))
        if earlier:
            before = max(earlier, key=lambda r: r.captured_on)
            c["bought_before"] = before.bought_past_month
            if newest.reviews is not None and before.reviews is not None:
                c["reviews_per_day"] = round((newest.reviews - before.reviews) / (newest_day - before.captured_on).days, 1)

    market_rows = await marketplace_candidates.load_rows(db, settings.market, ideas, today - timedelta(days=SNAPSHOT_DAYS))
    for key, m in marketplace_candidates.candidates(market_rows, ideas, MIN_GAP_DAYS, phrase_in_title).items():
        if key in cands:
            fill_from_marketplace(cands[key], m)
        else:
            cands[key] = {**_base(key, m["title"], m["price"], m["image_url"]), **m}

    all_phrases = own | ideas
    named = dict((await db.execute(select(MarketProductPhrase.asin, MarketProductPhrase.phrase).where(MarketProductPhrase.asin.in_(list(cands)))) ).all()) if cands else {}
    for asin, c in cands.items():  # its search phrase, else a client phrase its title names, else the phrase the AI gave the chart product
        c["social_phrase"] = c["phrase"] or phrase_in_title(c["title"], all_phrases) or named.get(asin)
    since = today - timedelta(days=SNAPSHOT_DAYS)
    ads = await amazon_ad_pressure(db, {p for c in cands.values() if c["marketplace"] == "amazon" and (p := c["phrase"] or c["social_phrase"])}, since)
    meta = await meta_ads(db, {p for c in cands.values() if (p := c["phrase"] or c["social_phrase"])}, settings.market, since)
    list_ads = await listing_ad_pressure(db, {c["list"] for c in cands.values() if c["marketplace"] != "amazon" and c["list"]}, settings.market, since)
    socials = await social_readings(db, sorted({c["social_phrase"] for c in cands.values() if c["social_phrase"]}), datetime.now(timezone.utc))
    formula = {r.phrase: r for r in (await db.execute(
        select(PhraseVirality).where(PhraseVirality.phrase.in_({c["social_phrase"] for c in cands.values() if c["social_phrase"]}))
    )).scalars().all()}
    weights = await _strength_weights(db)
    creator_posts = [(handle, text or "") for handle, text in (await db.execute(
        select(RawSignal.query, RawSignal.raw_text).where(
            RawSignal.query_set_version.like(CREATOR_TRACKING), RawSignal.ingested_at >= datetime.now(timezone.utc) - timedelta(days=CREATOR_DAYS))
    )).all()]
    this_week = today - timedelta(days=today.weekday())
    previous_stage: dict[str, str] = {}
    for asin, parts in (await db.execute(select(UpsidePick.asin, UpsidePick.parts).where(UpsidePick.week < this_week).order_by(UpsidePick.week.desc()))).all():
        previous_stage.setdefault(asin, (parts or {}).get("stage"))

    signals: dict[str, dict[str, float | None]] = {}
    for asin, c in cands.items():
        reading = socials.get(c["social_phrase"]) if c["social_phrase"] else None
        c["social_growth_pct"] = reading["momentum"]["growth_pct"] if reading else {}
        c["views_per_day"] = reading["reach"]["views_per_day"] if reading else None
        by = mentions(c["social_phrase"], creator_posts) if c["social_phrase"] and creator_posts else None
        c["creator_mentions"], c["mentioned_by"] = (None, []) if by is None else (len(by), by[:5])
        price = c["price"]
        cost = round(price * DEFAULT_COST_SHARE, 2) if price is not None else None
        margin = unit_margin(price, cost) if price is not None else None
        c.update(
            supplier_cost=cost, referral_fee=round(price * REFERRAL_FEE, 2) if price is not None else None,
            fulfilment_fee=fulfilment_fee(price) if price is not None else None, unit_margin=margin,
            monthly_upside=round(margin * c["bought_past_month"], 2) if margin is not None and c["bought_past_month"] else None,
        )
        bought, before = c["bought_past_month"], c["bought_before"]
        signals[asin] = {
            "bought": bought, "sales_growth": round(bought / before - 1, 6) if bought is not None and before else None,
            "reviews_per_day": c["reviews_per_day"], "chart_place": -c["chart_rank"] if c["chart_rank"] else None, "chart_climb": c["chart_change"],
            "hashtag_growth": max(c["social_growth_pct"].values(), default=None), "views_per_day": c["views_per_day"],
            "creator_mentions": c["creator_mentions"],
            "upside": c["monthly_upside"],
        }
    ranks = {name: percentiles({a: s[name] for a, s in signals.items()}) for name in next(iter(signals.values()), {})}


    items = []
    for asin, c in cands.items():
        def part(names):
            value = _mean([ranks[n].get(asin) for n in names])
            return None if value is None else round(value)

        sales, returns = part(PARTS["sales_speed"]), part(PARTS["returns"])
        row = formula.get(c["social_phrase"]) if c["social_phrase"] else None
        virality = round(row.score) if row is not None and row.signals else None  # a phrase with no signals has nothing to measure
        breakdown = [
            Measurement(part=p, name=n, value=None if virality is None else round(getattr(row, n), 3), percentile=None, weight=weights.get(n),
                        basis=((row.basis or {}).get({"velocity": "velocity", "volatility_penalty": "volatility"}.get(n, "")) if virality is not None else None))
            if p == "virality" else
            Measurement(part=p, name=n, value=signals[asin][n], percentile=None if ranks[n].get(asin) is None else round(ranks[n][asin]))
            for p, names in PARTS.items() for n in names
        ]
        parts = [p for p in (sales, virality) if p is not None]
        if not parts:
            continue
        score = round(statistics.fmean(MISSING_PART if p is None else p for p in (sales, virality)))  # est. returns is shown, not scored
        stage, stage_reason = lifecycle(sales_growth=signals[asin]["sales_growth"], chart_change=c["chart_change"], new_on_chart=c["new_on_chart"],
                                        new_in_search=c.pop("new_in_search"), hashtag_growth=signals[asin]["hashtag_growth"],
                                        previous_stage=previous_stage.get(asin))
        url, page = c.pop("url") or amazon_url(asin), c.pop("list")
        ad = ads.get(c["phrase"] or c["social_phrase"]) if c["marketplace"] == "amazon" else list_ads.get(page)  # each item's own marketplace
        items.append(UpsideItem(**c, url=url, sales_speed=sales, virality=virality, returns=returns,
                                score=score, parts_used=len(parts), breakdown=breakdown, stage=stage, stage_reason=stage_reason,
                                ad_pressure=ad, meta_ads=meta.get(c["phrase"] or c["social_phrase"])))
    items.sort(key=lambda i: (-i.score, -i.parts_used, -(i.sales_speed or 0), i.asin))
    # Colour and size variants of one product are separate listings that share the parent's reviews: keep the best-scoring one.
    # ponytail: same review count + same first four title words; a real parent-ASIN lookup if variants still slip through.
    seen, unique = set(), []
    for item in items:
        family = (item.reviews, " ".join(item.title.lower().split()[:4])) if item.reviews else (item.asin,)
        if family not in seen:
            seen.add(family)
            unique.append(item)
    return UpsideOut(industries=industries, candidates=len(unique), items=unique[:LIST_SIZE], checks=await checks(db))


async def _strength_weights(db) -> dict[str, float]:
    """The active scoring rules' trend_strength weights: the virality formula's, so Admin -> Scoring Rules moves both."""
    rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
    return dict(rule.params_json["trend_strength"]) if rule else {}


async def checks(db) -> Checks:
    """The 28-day results of this client's picks so far (tenant set on `db`)."""
    rows = (await db.execute(select(UpsidePick.score, UpsidePick.outcome).where(UpsidePick.outcome.is_not(None), UpsidePick.outcome != "no_data"))).all()
    counts = {k: sum(1 for _, o in rows if o == k) for k in ("rose", "held", "fell", "gone")}
    ordered = sorted(rows, key=lambda r: r[0])
    third = len(ordered) // 3

    def rose_pct(group):
        return round(100 * sum(1 for _, o in group if o == "rose") / len(group), 1) if group else None

    return Checks(checked=len(rows), **counts, top_rose_pct=rose_pct(ordered[-third:]) if third else None,
                  bottom_rose_pct=rose_pct(ordered[:third]) if third else None, enough=len(rows) >= MIN_CHECKED)
