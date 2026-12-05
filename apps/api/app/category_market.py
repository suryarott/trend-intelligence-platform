"""Market analysis of one department: its best-selling list on each marketplace of this server's market, side by side, with what the lists
say about the market (price band, discounts, ratings, how fast the list turns over) and a few plain sentences comparing the sites.

Where the lists come from (all in marketplace_listing_snapshots, page_type `bestseller`):
  amazon               Amazon's own Best Sellers chart of the department (query `bestsellers/<department>`; the scraper's amazon_charts)
  flipkart, myntra,    each site's search for the department sorted by its own best-selling / popularity order, page 1 (query
  snapdeal, target,    `<department>`; the scraper's site_bestsellers, each department read once a week). That order is the site's own
  bestbuy              ranking of what sells: no unit sales are shown or estimated
Departments use the Amazon chart codes (app/category_charts.LABELS), so one department shows Amazon and the other sites together.

Movement per product is measured as Trending by category does it (category_charts.chart_items): against the newest reading at least
COMPARE_DAYS older on the same site. Public data shared by every client: no RLS, nothing stored per client.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from statistics import median
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Date, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

from app.category_charts import BEST_SELLERS, TrendingItem, chart_items, compared_day, label_for, valid_path
from app.pricing_markets import HOME

AMAZON = "amazon"
SITE_NAMES = {"amazon": "Amazon", "flipkart": "Flipkart", "myntra": "Myntra", "snapdeal": "Snapdeal", "target": "Target", "bestbuy": "Best Buy"}
CHEAPER_PCT = 15  # a site's median price this much below or above Amazon's is called out; closer is the same band

_DAYS = text(
    """
    SELECT DISTINCT marketplace, captured_on FROM marketplace_listing_snapshots
    WHERE country = :country AND page_type = 'bestseller'
      AND ((marketplace = 'amazon' AND query = :chart) OR (marketplace <> 'amazon' AND query = :path))
      AND captured_on >= current_date - 90
    """
)

_ROWS = text(
    """
    SELECT marketplace, captured_on, rank, product_id, title, price, mrp, currency, rating, rating_count, url, image_url
    FROM marketplace_listing_snapshots
    WHERE country = :country AND page_type = 'bestseller' AND captured_on = ANY(:days)
      AND ((marketplace = 'amazon' AND query = :chart) OR (marketplace <> 'amazon' AND query = :path))
    ORDER BY marketplace, captured_on DESC, rank
    """
).bindparams(bindparam("days", type_=ARRAY(Date)))


class SiteBestSellers(BaseModel):
    marketplace: str
    name: str
    captured_on: date
    previous_on: date | None  # the reading movement is measured against; None until one is COMPARE_DAYS older
    products: int
    currency: str
    price_low: float | None  # the 25th percentile: half the list sells between price_low and price_high
    price_median: float | None
    price_high: float | None  # the 75th percentile
    rating_median: float | None
    ratings_median: int | None  # the median number of ratings: the social proof a newcomer competes with
    discounted_share: float | None  # share of the list priced below its MRP / list price, 0-1; None when the site shows no MRP
    discount_median_pct: float | None  # the median discount among those
    new_entrants: int | None  # on the list now, not in the compared reading; None until there is one
    items: list[TrendingItem]


class CategoryMarket(BaseModel):
    path: str
    label: str
    sites: list[SiteBestSellers]
    findings: list[str]  # plain sentences comparing the sites; numbers only, no verdicts


def _quartiles(values: list[float]) -> tuple[float | None, float | None, float | None]:
    """(25th, 50th, 75th percentile) by the nearest-rank method on the sorted values; Nones for an empty list."""
    if not values:
        return None, None, None
    ordered = sorted(values)
    at = lambda q: ordered[min(len(ordered) - 1, int(q * len(ordered)))]  # noqa: E731
    return at(0.25), float(median(ordered)), at(0.75)


def discount_pct(price: float | None, mrp: float | None) -> float | None:
    """Percent off the MRP / list price, or None when there is no higher MRP."""
    if price is None or mrp is None or mrp <= price or mrp <= 0:
        return None
    return round((mrp - price) * 100 / mrp, 1)


def summarize(marketplace: str, rows: list[Mapping[str, Any]], latest: date, previous: date | None) -> SiteBestSellers:
    """One site's list of `latest`, each product with its movement since `previous`, and what the list says about the market."""
    items = chart_items(rows, latest, previous, {})
    mrps = {r["product_id"]: (float(r["mrp"]) if r["mrp"] is not None else None) for r in rows if r["captured_on"] == latest}
    items = [i.model_copy(update={"mrp": mrps.get(i.asin)}) for i in items]
    prices = [i.price for i in items if i.price is not None]
    low, mid, high = _quartiles(prices)
    ratings = [i.rating for i in items if i.rating is not None]
    counts = [i.reviews for i in items if i.reviews is not None]
    with_mrp = [i for i in items if i.mrp is not None]
    discounts = [d for d in (discount_pct(i.price, i.mrp) for i in with_mrp) if d is not None]
    return SiteBestSellers(
        marketplace=marketplace, name=SITE_NAMES.get(marketplace, marketplace.title()), captured_on=latest, previous_on=previous,
        products=len(items), currency=items[0].currency if items else HOME.currency, price_low=low, price_median=mid, price_high=high,
        rating_median=round(median(ratings), 1) if ratings else None, ratings_median=int(median(counts)) if counts else None,
        discounted_share=round(len(discounts) / len(items), 2) if with_mrp and items else None,
        discount_median_pct=round(median(discounts), 1) if discounts else None,
        new_entrants=sum(i.new_on_chart for i in items) if previous else None, items=items)


def _money(value: float, currency: str) -> str:
    symbol = {"USD": "$", "INR": "₹"}.get(currency, f"{currency} ")
    return f"{symbol}{value:,.0f}" if value >= 100 else f"{symbol}{value:,.2f}"


def findings(sites: list[SiteBestSellers]) -> list[str]:
    """Plain sentences on what the lists show: each site's price against Amazon's, the deepest discounting, and turnover."""
    out = []
    amazon = next((s for s in sites if s.marketplace == AMAZON and s.price_median), None)
    for s in sites:
        if amazon is None or s is amazon or not s.price_median or s.currency != amazon.currency:
            continue
        gap = round((s.price_median - amazon.price_median) * 100 / amazon.price_median)
        if abs(gap) >= CHEAPER_PCT:
            out.append(f"{s.name}'s best sellers sell at a median {_money(s.price_median, s.currency)}, {abs(gap)}% "
                       f"{'below' if gap < 0 else 'above'} Amazon's {_money(amazon.price_median, amazon.currency)}.")
        else:
            out.append(f"{s.name} and Amazon sell their best sellers in the same price band (median {_money(s.price_median, s.currency)} "
                       f"against {_money(amazon.price_median, amazon.currency)}).")
    discounted = [s for s in sites if s.discounted_share and s.discount_median_pct]
    if discounted:
        deep = max(discounted, key=lambda s: s.discount_median_pct or 0)
        out.append(f"{deep.name} discounts the most: {round(deep.discounted_share * 100)}% of its best sellers are below MRP, "
                   f"by a median {deep.discount_median_pct:g}%.")
    for s in sites:
        if s.new_entrants and s.products:
            out.append(f"{s.new_entrants} of {s.name}'s {s.products} best sellers are new since {s.previous_on.isoformat()}.")
    proven = [s for s in sites if s.ratings_median]
    if proven:
        hardest = max(proven, key=lambda s: s.ratings_median or 0)
        out.append(f"The bar to compete is highest on {hardest.name}: its best sellers have a median {hardest.ratings_median:,} ratings"
                   f"{f' at {hardest.rating_median:g}★' if hardest.rating_median else ''}.")
    return out


def build_market(path: str, label: str, rows: list[Mapping[str, Any]], days: Mapping[str, list[date]]) -> CategoryMarket:
    """Every site's list (`days` = each site's reading days, newest first), Amazon first, then by name."""
    sites = []
    for marketplace, site_days in days.items():
        latest, previous = site_days[0], compared_day(site_days)
        mine = [r for r in rows if r["marketplace"] == marketplace]
        sites.append(summarize(marketplace, mine, latest, previous))
    sites.sort(key=lambda s: (s.marketplace != AMAZON, s.name))
    return CategoryMarket(path=path, label=label, sites=sites, findings=findings(sites))


async def category_market(db, path: str) -> CategoryMarket | None:
    """One department's market analysis, or None when no site has a best-seller reading. Raises ValueError for a code that is not one."""
    if not valid_path(path):
        raise ValueError(f"Not a chart category: {path!r}")
    params = {"country": HOME.country, "chart": f"{BEST_SELLERS}/{path}", "path": path}
    days: dict[str, list[date]] = {}
    for marketplace, day in (await db.execute(_DAYS, params)).all():
        days.setdefault(marketplace, []).append(day)
    if not days:
        return None
    days = {m: sorted(d, reverse=True) for m, d in days.items()}
    wanted = sorted({d for site_days in days.values() for d in (site_days[0], compared_day(site_days)) if d})
    rows = [dict(r) for r in (await db.execute(_ROWS, {**params, "days": wanted})).mappings().all()]
    # A day read on one site may be another's compared day: keep each site's own two days only.
    keep = {m: {d[0], compared_day(d)} for m, d in days.items()}
    rows = [r for r in rows if r["captured_on"] in keep[r["marketplace"]]]
    return build_market(path, label_for(HOME.country, path), rows, days)
