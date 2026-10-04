"""The Google Trends market-trend reading of a product, as the API uses it.

The forecasting engine fetches one reading per search keyword each week
(apps/forecasting-engine/app/jobs/market_trend_refresh.py) into
keyword_market_trends; this module only finds the right row and turns its 0-100
score (50 = flat) into the two things scoring uses:

  - an opportunity factor in [-1, 1] (opportunity.py, rule opportunity.market_trend_weight)
  - a restock-uplift multiplier (purchase_recommendation.py, rule
    purchase_recommendation.market_trend)

Both are off for every rule version that doesn't carry those parameters.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import KeywordMarketTrend, Product

DEFAULT_MAX_AGE_DAYS = 21


def search_keyword(product: Product) -> str | None:
    """What the engine searched Google Trends for: the product's short search
    phrase (AI-extracted at import, app/llm.py) or else its name. Must stay in
    step with keyword_for_product in the forecasting engine's product_keywords.py."""
    attrs = product.attributes or {}
    phrases = attrs.get("search_query") or []
    raw = phrases[0] if phrases else product.name
    return " ".join(str(raw).lower().split()) or None


async def readings_for(db, keywords: list[str], max_age_days: int = DEFAULT_MAX_AGE_DAYS) -> dict[str, KeywordMarketTrend]:
    """{keyword: reading} for keywords with a usable (status ok, scored, fresh) reading."""
    if not keywords:
        return {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=max_age_days)
    rows = (
        await db.execute(
            select(KeywordMarketTrend).where(
                KeywordMarketTrend.keyword.in_(set(keywords)),
                KeywordMarketTrend.status == "ok",
                KeywordMarketTrend.score.is_not(None),
                KeywordMarketTrend.fetched_at >= cutoff,
            )
        )
    ).scalars()
    return {r.keyword: r for r in rows}


def opportunity_factor(score: float) -> float:
    """-1 (collapsing) .. 0 (flat) .. +1 (surging)."""
    return max(-1.0, min(1.0, (float(score) - 50) / 50))


def restock_multiplier(score: float, params: dict) -> float:
    """Restock uplift multiplier: 1 + weight * factor, clamped to the rule's bounds."""
    raw = 1 + params["weight"] * opportunity_factor(score)
    return max(params["min_multiplier"], min(params["max_multiplier"], raw))
