"""Everything the platform knows about each of a client's products, in one list: what the analysis that runs after an upload
(app/pipeline.py) collected, put together for the screen. One row per product:

  market       the Google Trends reading: score (0-100, 50 = flat), direction, 4-week and yearly change, the last 26 weeks
  volume       how many searches a month, and the 3-month trend
  seasonal     "in each of the last two years this stretch of the year rose / fell by at least X%" (a pattern, not a forecast of sales)
  social       the topic's attention on TikTok, Instagram and YouTube: reach (views a day of recent videos and its rank among the
               products we track) and momentum (weekly change in a hashtag's posts), measured, with no score (app/virality.py)
  price        where the client's price sits in the Google Shopping market (when followed)
  forecast     the product's demand forecast from its own sales, or an early read, or "waiting for sales"
  opportunity  how many market trends match it and the best action
  restock      the recommended quantity and urgency

Every read is tenant-scoped by row-level security: the caller's session already has its organization set. Sections that have
no data are None, never invented.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import and_, func, select

from app.ad_guidance import ad_guidance
from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import (
    KeywordMarketTrend, KeywordSearchVolume, KeywordSeasonalOutlook, Opportunity, Organization, Product, ProductPriceTracking, PurchaseRecommendation,
    SocialHashtagCounter, StagedRawSignal, Trend, TrendProductMapping,
)
from app.outcome_ledger import best_recommendation
from app.phrases import broader_phrases
from app.product_forecasts import forecast_product, load_inputs, today_utc
from app.virality import BATCH_HOURS, social_reading, velocity

CURVE_WEEKS = 26
ACTION_RANK = {"ACT_NOW": 0, "TEST": 1, "MARKET": 2, "MONITOR": 3, "IGNORE": 4}
VIDEO_SOURCES = ("apify_tiktok", "apify_youtube")


def hashtag_for(keyword: str) -> str | None:
    """"dog bed" -> "dogbed": the same rule as the ingestion engine's (app/connectors/apify_counters.py)."""
    tag = re.sub(r"[\W_]+", "", keyword.lower())  # letters of any language and digits, the way people write a tag
    return tag if 3 <= len(tag) <= 40 else None


def hashtag_candidates(keyword: str) -> list[str]:
    """The tags a phrase may be counted under, most specific first (the engine's hashtag_candidates): a long phrase is rarely a
    tag anyone uses, so "foldable aluminum laptop stand" may be counted as #laptopstand."""
    tags: list[str] = []
    for phrase in (keyword, *broader_phrases(keyword)):
        tag = hashtag_for(phrase)
        if tag and tag not in tags:
            tags.append(tag)
    return tags


def _counters_for(candidates: list[str], counters: dict[str, list[dict]]) -> list[dict]:
    """The counts of the candidate tag with the most posts (the engine's tag_for: a bigger count shows growth sooner), the most
    specific one on a tie."""
    counted = [t for t in candidates if t in counters]
    if not counted:
        return []
    size = lambda t: max((c["posts_total"] or 0) for c in counters[t])  # noqa: E731
    return counters[max(counted, key=lambda t: (size(t), -candidates.index(t)))]


def _volume(keyword: str, volumes: dict) -> dict | None:
    """The phrase's own monthly searches, else those of the closest broader phrase that has any (and which one it was).
    The clickstream has nothing for a phrase longer than people search, which showed as 0."""
    for phrase in (keyword, *broader_phrases(keyword)):
        row = volumes.get(phrase)
        if row is not None and row.search_volume:
            growth = None if row.search_volume_growth_pct is None else float(row.search_volume_growth_pct)
            return {"monthly": row.search_volume, "growth_pct": growth, "read_as": None if phrase == keyword else phrase}
    return None


def _market(reading: KeywordMarketTrend | None) -> dict | None:
    if reading is None:
        return None
    metrics = reading.metrics or {}
    curve = [float(v) for _, v in (reading.series or [])][-CURVE_WEEKS:]
    return {
        "score": float(reading.score), "direction": reading.direction, "momentum_4w": metrics.get("momentum_4w"),
        "yoy": metrics.get("yoy"), "read_as": metrics.get("read_as"), "curve": curve, "fetched_at": reading.fetched_at,
    }


async def _price(db, product: Product, org: Organization, tracked_count: int) -> dict | None:
    from app.routers.pricing import _build  # the same comparison the product page shows

    if (await db.get(ProductPriceTracking, product.id)) is None:
        return None
    built = (await _build(db, product, org, tracked_count)).model_dump()
    market, own = built.get("market") or {}, built.get("own") or {}
    return {
        "state": built["state"], "median": market.get("median"), "low": market.get("p25"), "high": market.get("p75"),
        "currency": built["currency"], "own_price": own.get("price"), "position": own.get("position"), "index": own.get("index"),
        "checked_at": built.get("checked_at"),
    }


MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _stretch(as_of: date) -> tuple[str, str]:
    """("Sep–Nov", "Jun–Aug") for data through August: the three months the read is about, and the three it is measured against."""
    m = as_of.month - 1
    span = lambda first: f"{MONTH_NAMES[first % 12]}–{MONTH_NAMES[(first + 2) % 12]}"  # noqa: E731
    return span(m + 1), span(m - 2)


def _seasonal(keyword: str, outlooks: dict) -> dict | None:
    """The seasonal read of the phrase, else of the closest broader phrase that has one (and which). A phrase the engine could not read
    (too few searches or too little history) is passed over; None when nothing could be read. `both_years_pct` is the SMALLER of the two
    years' changes for a ramp and the smaller fall for a dip, i.e. the number that held in each year."""
    for phrase in (keyword, *broader_phrases(keyword)):
        row = outlooks.get(phrase)
        if row is None or row.signal == "insufficient" or row.as_of is None:
            continue
        years = [float(row.last_year_pct), float(row.two_years_ago_pct)]
        stretch, versus = _stretch(row.as_of)
        return {
            "signal": row.signal, "as_of": row.as_of.isoformat()[:7], "stretch": stretch, "versus": versus,
            "last_year_pct": years[0], "two_years_ago_pct": years[1],
            "both_years_pct": min(years) if row.signal == "ramp" else max(years) if row.signal == "dip" else None,
            "read_as": None if phrase == keyword else phrase,
        }
    return None


async def _video_collections(db, now: datetime) -> dict[str, tuple[dict | None, list[dict], datetime]]:
    """{phrase: (its velocity, its videos, when collected)} for every phrase with videos in the last 90 days, from each phrase's NEWEST
    collection only (its videos collected within BATCH_HOURS of the latest), read as of the day they were collected: views a day does
    not fade as the days pass. From the ingestion engine's own table, not raw_signals: the videos are there the moment they are
    collected, while raw_signals only gets them after the (slow) ingest of everything else waiting. Rows are kept after processing."""
    newest = (
        select(StagedRawSignal.query.label("phrase"), func.max(StagedRawSignal.scraped_at).label("at"))
        .where(StagedRawSignal.source.in_(VIDEO_SOURCES), StagedRawSignal.query.is_not(None), StagedRawSignal.scraped_at >= now - timedelta(days=90))
        .group_by(StagedRawSignal.query)
        .subquery()
    )
    rows = (await db.execute(
        select(StagedRawSignal, newest.c.at).join(
            newest, and_(StagedRawSignal.query == newest.c.phrase, StagedRawSignal.scraped_at >= newest.c.at - timedelta(hours=BATCH_HOURS))
        ).where(StagedRawSignal.source.in_(VIDEO_SOURCES))
    )).all()
    grouped: dict[str, tuple[list[dict], datetime]] = {}
    for s, at in rows:
        m = s.metrics or {}
        videos, _ = grouped.setdefault((s.query or "").lower(), ([], at))
        videos.append({"views": m.get("views"), "likes": m.get("likes"), "comments": m.get("comments"), "shares": m.get("shares"), "published_at": s.published_at})
    return {phrase: (velocity(videos, at), videos, at) for phrase, (videos, at) in grouped.items()}


async def social_readings(db, phrases: list[str], now: datetime) -> dict[str, dict]:
    """{phrase: social_reading} for each phrase: its hashtags' post counts, its newest videos, and where its views a day rank among every
    phrase with videos (the panel). Shared by the Analysis table and the Discover page's viral list."""
    tags = {k: hashtag_candidates(k) for k in phrases}
    counters: dict[str, list[dict]] = {}
    tag_set = sorted({t for candidates in tags.values() for t in candidates})
    if tag_set:
        for c in (await db.execute(select(SocialHashtagCounter).where(SocialHashtagCounter.hashtag.in_(tag_set)))).scalars().all():
            counters.setdefault(c.hashtag, []).append({
                "platform": c.platform, "captured_on": c.captured_on, "posts_total": c.posts_total, "views_total": c.views_total,
            })
    collections = await _video_collections(db, now)
    panel = {phrase: v["views_per_day"] for phrase, (v, _videos, _at) in collections.items() if v}
    panel_phrases = sorted({p for k in panel for p in (k, *broader_phrases(k))})  # monthly searches of the panel's phrases, for "vs size"
    volumes = {v.keyword: v for v in (await db.execute(select(KeywordSearchVolume).where(KeywordSearchVolume.keyword.in_(panel_phrases)))).scalars().all()} if panel_phrases else {}
    panel_searches = {phrase: v["monthly"] for phrase in panel if (v := _volume(phrase, volumes))}
    out = {}
    for kw in phrases:
        _velocity, videos, collected_at = collections.get(kw, (None, [], None))
        out[kw] = social_reading(kw, _counters_for(tags[kw], counters), videos, panel, collected_at, panel_searches)
    return out


async def build_insights(db, org: Organization) -> list[dict]:
    now = datetime.now(timezone.utc)
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS).order_by(Product.created_at))).scalars().all()
    if not products:
        return []
    keywords = {p.id: search_keyword(p) for p in products}
    wanted = sorted({k for k in keywords.values() if k})
    volume_phrases = sorted({p for k in wanted for p in (k, *broader_phrases(k))})

    readings = {
        r.keyword: r for r in (await db.execute(
            select(KeywordMarketTrend).where(KeywordMarketTrend.keyword.in_(wanted), KeywordMarketTrend.status.in_(("ok", "broader")), KeywordMarketTrend.score.is_not(None))
        )).scalars().all()
    }
    volumes = {v.keyword: v for v in (await db.execute(select(KeywordSearchVolume).where(KeywordSearchVolume.keyword.in_(volume_phrases)))).scalars().all()}
    outlooks = {o.keyword: o for o in (await db.execute(select(KeywordSeasonalOutlook).where(KeywordSeasonalOutlook.keyword.in_(volume_phrases)))).scalars().all()}
    socials = await social_readings(db, wanted, now)

    rows, stockouts = await load_inputs(db, [p.id for p in products])
    today = today_utc()
    recs: dict = {}
    for r in (await db.execute(select(PurchaseRecommendation))).scalars().all():
        recs.setdefault(r.product_id, []).append(r)
    mapped: dict = {}
    for product_id, trend_name, action in (await db.execute(
        select(TrendProductMapping.product_id, Trend.name, Opportunity.action)
        .join(Trend, Trend.id == TrendProductMapping.trend_id)
        .join(Opportunity, Opportunity.trend_id == TrendProductMapping.trend_id)
        .where(Opportunity.status == "active")
    )).all():
        mapped.setdefault(product_id, []).append((ACTION_RANK.get(action, 9), action, trend_name))

    # One read of the client's tracked products, not one lookup and one count per product: loaded into the session, the per-product
    # `db.get` in _price and _build is answered from it (the page used to run 70 statements for 15 products, 45 of them on this table).
    tracking = (await db.execute(select(ProductPriceTracking))).scalars().all()
    tracked_count = sum(1 for t in tracking if t.status == "active")

    out = []
    for p in products:
        kw = keywords[p.id]
        reading = readings.get(kw) if kw else None
        social = socials.get(kw) if kw else None
        forecast = forecast_product(rows, stockouts, p.id, today)
        if forecast["state"] == "ready":
            fc = {"state": "ready", "basis": "own", "weekly": round(forecast["baseline_weekly"], 1), "weeks_of_history": forecast["weeks_of_history"]}
        elif forecast.get("early"):
            fc = {"state": "early", "basis": "early", "weekly": round(forecast["early"]["baseline_weekly"], 1), "weeks_of_history": forecast["weeks_of_history"]}
        else:
            fc = {"state": forecast["state"], "basis": None, "weekly": None, "weeks_of_history": forecast["weeks_of_history"]}
        best = best_recommendation(recs.get(p.id, []))
        trends = sorted(mapped.get(p.id, []))
        out.append({
            "product_id": p.id, "name": p.name, "sku": p.sku, "category": p.category, "keyword": kw, "image_url": p.image_url,
            "market": _market(reading),
            "volume": _volume(kw, volumes) if kw else None,
            "seasonal": _seasonal(kw, outlooks) if kw else None,
            "social": social,
            "price": await _price(db, p, org, tracked_count),
            "forecast": fc,
            "opportunity": {"matched_trends": len(trends), "best_action": trends[0][1] if trends else None, "top_trend": trends[0][2] if trends else None},
            "restock": None if best is None else {"recommended_qty": best.recommended_qty, "risk_level": best.risk_level, "trend_driven": best.trend_driven},
        })
        out[-1]["ads"] = ad_guidance(out[-1])  # scale up / hold / pull back ad spend, from the row's own demand, stock and price
    return out
