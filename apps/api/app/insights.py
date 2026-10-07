"""Everything the platform knows about each of a client's products, in one list: what the analysis that runs after an upload
(app/pipeline.py) collected, put together for the screen. One row per product:

  market       the Google Trends reading: score (0-100, 50 = flat), direction, 4-week and yearly change, the last 26 weeks
  volume       how many searches a month, and the 3-month trend
  virality     how fast the topic is spreading on TikTok, Instagram and YouTube (app/virality.py)
  price        where the client's price sits in the Google Shopping market (when followed)
  forecast     the product's demand forecast from its own sales, or an early read, or "waiting for sales"
  opportunity  how many market trends match it and the best action
  restock      the recommended quantity and urgency

Every read is tenant-scoped by row-level security: the caller's session already has its organization set. Sections that have
no data are None, never invented.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.market_trend import search_keyword
from app.market_watchlist import WATCH_STATUS
from app.models import (
    KeywordMarketTrend, KeywordSearchVolume, Opportunity, Organization, Product, ProductPriceTracking, PurchaseRecommendation,
    SocialHashtagCounter, StagedRawSignal, Trend, TrendProductMapping,
)
from app.outcome_ledger import best_recommendation
from app.phrases import broader_phrases
from app.product_forecasts import forecast_product, load_inputs, today_utc
from app.virality import VIDEO_WINDOW_DAYS, virality

CURVE_WEEKS = 26
MIN_TAG_POSTS = 100  # a hashtag with fewer posts is not one people use (TikTok answers for any string); kept in step with the ingestion engine's social_counters_min_tag_posts
ACTION_RANK = {"ACT_NOW": 0, "TEST": 1, "MARKET": 2, "MONITOR": 3, "IGNORE": 4}
VIDEO_SOURCES = ("apify_tiktok", "apify_youtube")


def hashtag_for(keyword: str) -> str | None:
    """"dog bed" -> "dogbed": the same rule as the ingestion engine's (app/connectors/apify_counters.py)."""
    tag = re.sub(r"[^a-z0-9]", "", keyword.lower())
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
    """The counts of the most specific tag that has a real conversation (MIN_TAG_POSTS posts on a platform), else of the most
    specific one with any count at all."""
    established = next((t for t in candidates if any((c["posts_total"] or 0) >= MIN_TAG_POSTS for c in counters.get(t, []))), None)
    any_count = next((t for t in candidates if t in counters), None)
    chosen = established or any_count
    return counters[chosen] if chosen else []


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


async def _price(db, product: Product, org: Organization) -> dict | None:
    from app.routers.pricing import _build  # the same comparison the product page shows

    if (await db.get(ProductPriceTracking, product.id)) is None:
        return None
    built = (await _build(db, product, org)).model_dump()
    market, own = built.get("market") or {}, built.get("own") or {}
    return {
        "state": built["state"], "median": market.get("median"), "low": market.get("p25"), "high": market.get("p75"),
        "currency": built["currency"], "own_price": own.get("price"), "position": own.get("position"), "index": own.get("index"),
        "checked_at": built.get("checked_at"),
    }


async def build_insights(db, org: Organization) -> list[dict]:
    now = datetime.now(timezone.utc)
    products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS).order_by(Product.created_at))).scalars().all()
    if not products:
        return []
    keywords = {p.id: search_keyword(p) for p in products}
    wanted = sorted({k for k in keywords.values() if k})
    tags = {k: hashtag_candidates(k) for k in wanted}
    volume_phrases = sorted({p for k in wanted for p in (k, *broader_phrases(k))})

    readings = {
        r.keyword: r for r in (await db.execute(
            select(KeywordMarketTrend).where(KeywordMarketTrend.keyword.in_(wanted), KeywordMarketTrend.status.in_(("ok", "broader")), KeywordMarketTrend.score.is_not(None))
        )).scalars().all()
    }
    volumes = {v.keyword: v for v in (await db.execute(select(KeywordSearchVolume).where(KeywordSearchVolume.keyword.in_(volume_phrases)))).scalars().all()}
    counters: dict[str, list[dict]] = {}
    tag_set = sorted({t for candidates in tags.values() for t in candidates})
    if tag_set:
        for c in (await db.execute(select(SocialHashtagCounter).where(SocialHashtagCounter.hashtag.in_(tag_set)))).scalars().all():
            counters.setdefault(c.hashtag, []).append({
                "platform": c.platform, "captured_on": c.captured_on, "posts_total": c.posts_total, "views_total": c.views_total,
            })
    videos: dict[str, list[dict]] = {}
    # From the ingestion engine's own table, not raw_signals: the videos are there the moment they are collected, while raw_signals
    # only gets them after the (slow) ingest of everything else waiting. Rows are kept after they are processed.
    for s in (await db.execute(
        select(StagedRawSignal).where(StagedRawSignal.source.in_(VIDEO_SOURCES), StagedRawSignal.query.in_(wanted), StagedRawSignal.published_at >= now - timedelta(days=VIDEO_WINDOW_DAYS))
    )).scalars().all():
        m = s.metrics or {}
        videos.setdefault((s.query or "").lower(), []).append({
            "views": m.get("views"), "likes": m.get("likes"), "comments": m.get("comments"), "shares": m.get("shares"), "published_at": s.published_at,
        })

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

    out = []
    for p in products:
        kw = keywords[p.id]
        reading = readings.get(kw) if kw else None
        tag_counters = _counters_for(tags.get(kw, []), counters) if kw else []
        v = virality(tag_counters, videos.get(kw or "", []), reading.direction if reading else None, now) if kw else None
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
            "virality": v,
            "price": await _price(db, p, org),
            "forecast": fc,
            "opportunity": {"matched_trends": len(trends), "best_action": trends[0][1] if trends else None, "top_trend": trends[0][2] if trends else None},
            "restock": None if best is None else {"recommended_qty": best.recommended_qty, "risk_level": best.risk_level, "trend_driven": best.trend_driven},
        })
    return out
