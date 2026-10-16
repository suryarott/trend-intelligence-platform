"""Amazon US Best Sellers charts, one snapshot per list about every 6 days: what sells across the market, the market-wide half of "trendy"
(the other half, what sells under a client's own phrases, is app/connectors/amazon_products.py). Two weekly snapshots show which products
climb, which are new on a chart, and which fall (apps/api app/bestsellers.py).

Apify `s-r/amazon-bestsellers`, pay per event: $3 per 1,000 products and $0.002 a run (probe of 2026-10-11: 45 products and 6 runs, the account's
usage moved by $0.145). A small community Actor (2 users, no ratings that day), so it may break: Keepa or Rainforest are the sturdier paid
alternatives, each needing an account.

Probe findings that shape this module:
- Rank is Amazon's own and the only popularity figure: no sales numbers. Price, rating and review counts are on almost every row.
- The cost is not in the run's `usageTotalUsd` (it reads 0 for a pay-per-event Actor); it is the events charged, so the cost recorded here is
  counted from the rows the Actor returned.
- Movers & Shakers returned nothing on any try and New Releases looked like a copy of Best Sellers, so only Best Sellers is read.
- A department with no readable product tiles returns no rows (apparel, shoes, jewelry and luggage as top-level departments did): a list that
  returns nothing is reported as failed, and the lists below use codes that were each checked to return the right products.
- The Actor takes at most 60 products a list.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date

import httpx

from app.config import settings
from app.connectors.amazon_products import image_link
from app.connectors.apify_social import POLL_WAIT_SECONDS, _run_actor, check_monthly_budget
from app.raw_archive import archive

ACTOR = "s-r/amazon-bestsellers"
MARKETPLACE = "com"
PRICE_PER_PRODUCT = 0.003
PRICE_PER_RUN = 0.002
_ASIN = re.compile(r"^[A-Z0-9]{10}$")  # it ends up in a product link, so nothing else gets through


@dataclass(frozen=True)
class Chart:
    key: str  # Amazon's own code for the list, as the Actor takes it
    label: str
    industry: str  # one of the app's industries (apps/api app/market_ideas.py): a client sees the charts of the industries it chose


# Every code was run on 2026-10-11 and returned the products it names. Order is the order clients see within an industry.
CHARTS: tuple[Chart, ...] = (
    Chart("sporting-goods/3408271", "Strength training equipment", "Fitness & Gym Equipment"),
    Chart("hpc/3764441", "Sports nutrition and supplements", "Health & Nutritional Supplements"),
    Chart("sporting-goods", "Sports & Outdoors", "Outdoor & Sporting Equipment"),
    Chart("fashion/1040658", "Men's clothing", "Apparel & Footwear"),
    Chart("fashion/1040660", "Women's clothing", "Apparel & Footwear"),
    Chart("fashion/679255011", "Men's shoes", "Apparel & Footwear"),
    Chart("fashion/679337011", "Women's shoes", "Apparel & Footwear"),
    Chart("electronics", "Electronics", "Consumer Electronics"),
    Chart("home-garden", "Home & Kitchen", "Home Goods & Furniture"),
    Chart("kitchen", "Kitchen & Dining", "Home Goods & Furniture"),
    Chart("beauty", "Beauty & Personal Care", "Beauty & Personal Care"),
    Chart("pet-supplies", "Pet Supplies", "Pet Supplies"),
    Chart("pet-supplies/2975312011", "Dog supplies", "Pet Supplies"),
    Chart("grocery", "Grocery & Gourmet Food", "Food & Beverage"),
    Chart("toys-and-games", "Toys & Games", "Toys & Games"),
    Chart("baby-products", "Baby", "Baby & Kids Products"),
    Chart("fashion/7192394011", "Jewelry", "Jewelry & Accessories"),
    Chart("automotive", "Automotive", "Automotive & Motorcycle"),
    Chart("office-products", "Office Products", "Office & Business Supplies"),
    Chart("fashion/9479199011", "Luggage & travel gear", "Travel & Luggage"),
    Chart("hi", "Tools & Home Improvement", "Tools & Home Improvement"),
    Chart("arts-crafts", "Arts, Crafts & Sewing", "Arts, Crafts & Hobbies"),
)


def chart_input(chart: Chart, limit: int) -> dict:
    return {"category": chart.key, "marketplace": MARKETPLACE, "list_type": "bestsellers", "limit": limit}


def _int(value) -> int | None:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def _decimal(value, low: float, high: float) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 2) if low <= number <= high else None


def parse_chart(items: list, chart: Chart, today: date) -> list[dict]:
    """Rows for amazon_bestseller_snapshots. A product without a real ASIN, a rank or a title is skipped, and so is a repeat of an ASIN."""
    rows: list[dict] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        asin = str(item.get("asin") or "").strip().upper()
        rank = _int(item.get("rank"))
        title = " ".join(str(item.get("title") or "").split())[:500]
        if not _ASIN.match(asin) or not rank or not title or asin in seen:
            continue
        seen.add(asin)
        rows.append({
            "captured_on": today, "marketplace": MARKETPLACE, "list_key": chart.key, "list_label": chart.label, "industry": chart.industry,
            "rank": rank, "asin": asin, "title": title,
            "price": _decimal(item.get("price"), 0.01, 1_000_000), "rating": _decimal(item.get("rating"), 0, 5), "reviews": _int(item.get("reviews_count")),
            "image_url": image_link(item.get("image_url") or item.get("image")),
        })
    return rows


@dataclass
class ChartResult:
    rows: list[dict] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    run_ids: list[str] = field(default_factory=list)
    cost_usd: float = 0.0


async def fetch_bestsellers(charts: list[Chart], today: date) -> ChartResult:
    """The top `amazon_bestsellers_per_list` products of each chart. One list's failure never affects another's."""
    result = ChartResult()
    limit = settings.amazon_bestsellers_per_list
    headers = {"Authorization": f"Bearer {settings.apify_api_token}"}
    async with httpx.AsyncClient(timeout=POLL_WAIT_SECONDS + 30, headers=headers) as client:
        await check_monthly_budget(client)  # raises ApifyBudgetReached at the monthly budget
        semaphore = asyncio.Semaphore(settings.apify_max_concurrent_runs)

        async def run(chart: Chart):
            async with semaphore:
                return await _run_actor(client, ACTOR, chart_input(chart, limit), limit, settings.amazon_bestsellers_timeout_seconds)

        outcomes = await asyncio.gather(*(run(c) for c in charts), return_exceptions=True)
    for chart, outcome in zip(charts, outcomes):
        if isinstance(outcome, BaseException):
            result.failed.append(f"{chart.key}: {outcome}")
            continue
        result.run_ids.append(outcome.run_id)
        await archive("api", "apify_amazon_bestsellers", outcome.items, list_key=chart.key, run_id=outcome.run_id, problem=outcome.problem)  # the full record, empty runs too
        result.cost_usd += PRICE_PER_RUN + PRICE_PER_PRODUCT * len(outcome.items)  # billed per product returned, usable or not
        rows = parse_chart(outcome.items, chart, today)
        if not rows:
            result.failed.append(f"{chart.key}: no usable products" + (f" ({outcome.problem})" if outcome.problem else ""))
            continue
        result.rows.extend(rows)
    return result
