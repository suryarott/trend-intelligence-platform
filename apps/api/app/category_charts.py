"""Trending by category: what is climbing Amazon's Best Sellers chart of one department, how fast each product moves, and the department's
New Releases, in this server's market (amazon.com for US, amazon.in for IN).

The charts are read by the product scraper (repo suryarott/product-scraper, adapters/amazon_charts.py: plain HTTP, no proxy, no paid API)
for every `amazon_chart` row on its watchlist, and land in marketplace_listing_snapshots (apps/ingestion-engine app/connectors/scrape_feed.py:
marketplace `amazon`, country US/IN, page_type `bestseller` or `new_arrivals`, query = the chart code such as `bestsellers/kitchen`).
Public data shared by every client: no RLS, nothing stored per client.

Amazon serves Movers & Shakers to robots as an empty list, so "trending" is worked out here from two readings of the Best Sellers chart:
the newest one and the newest one at least COMPARE_DAYS older (a weekly comparison, whatever the scraper's schedule). Per product:

  rank_change       places climbed since that reading (negative = fell); None when it was not on the chart then
  places_per_week   rank_change scaled to 7 days
  reviews_per_day   new ratings a day between the two readings. Amazon's count, so it lags sales and some sellers push it: a pace to
                    compare products by, not a sales figure. None when either count is missing or the count went down (Amazon merges
                    and removes ratings)
  new_on_chart      on the chart now, not in that reading
  bought_past_month Amazon's own rounded "bought in the past month": from the product's own page (bestseller_product_snapshots, the
                    scraper's amazon_products source, top 10 of each Best Sellers chart) when read in the last BOUGHT_DAYS days, else
                    the newest search snapshot (amazon_listing_snapshots) that showed it. The chart pages do not show it

From the product page (bestseller_product_snapshots, migration 0106), for the top 10 of each Best Sellers chart:

  bsr, bsr_category Amazon's Best Sellers Rank in the product's main category, from its newest page reading
  bsr_change        places gained in that rank since its page reading at least COMPARE_DAYS older (negative = fell); None until
                    there is one. A main-category rank covers every product in the category, so it moves more than the chart rank
  mrp, seller       the list price / MRP and the seller the page showed

Rank is Amazon's own and the only popularity figure on a chart: there are no unit sales here, and none are estimated.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy import Date, String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

from app.bestsellers import amazon_url
from app.pricing_markets import HOME

COMPARE_DAYS = 7  # the scraper's own review_velocity window (its backend/signals.py VELOCITY_MIN_DAYS): closer counts are mostly rounding
BOUGHT_DAYS = 35  # "bought in the past month" older than a month describes another month
BEST_SELLERS, NEW_RELEASES = "bestsellers", "new-releases"
PAGE_TYPES = {BEST_SELLERS: "bestseller", NEW_RELEASES: "new_arrivals"}
_PATH = re.compile(r"^[a-z0-9-]+(?:/\d+)?$")  # the scraper's chart_key without its list: a department, optionally one numbered node

# The departments put on the scraper's watchlist for each market (both lists, Best Sellers and New Releases), with the names clients see.
# A chart that has readings but is missing here still shows, under a name made from its code.
LABELS: dict[str, dict[str, str]] = {
    "US": {
        "arts-crafts": "Arts, Crafts & Sewing",
        "automotive": "Automotive",
        "baby-products": "Baby",
        "beauty": "Beauty & Personal Care",
        "electronics": "Electronics",
        "fashion/1040658": "Men's clothing",
        "fashion/1040660": "Women's clothing",
        "fashion/679255011": "Men's shoes",
        "fashion/679337011": "Women's shoes",
        "fashion/7192394011": "Women's jewelry",
        "fashion/9479199011": "Luggage & travel gear",
        "grocery": "Grocery & Gourmet Food",
        "hi": "Tools & Home Improvement",
        "home-garden": "Home & Kitchen",
        "hpc": "Health & Household",
        "kitchen": "Kitchen & Dining",
        "office-products": "Office Products",
        "pet-supplies": "Pet Supplies",
        "sporting-goods": "Sports & Outdoors",
        "toys-and-games": "Toys & Games",
    },
    "IN": {
        "apparel": "Clothing & Accessories",
        "automotive": "Car & Motorbike",
        "baby": "Baby Products",
        "beauty": "Beauty",
        "computers": "Computers & Accessories",
        "electronics": "Electronics",
        "garden": "Garden & Outdoors",
        "grocery": "Grocery & Gourmet Foods",
        "home-improvement": "Home Improvement",
        "hpc": "Health & Personal Care",
        "jewelry": "Jewellery",
        "kitchen": "Home & Kitchen",
        "luggage": "Bags, Wallets & Luggage",
        "office": "Office Products",
        "pet-supplies": "Pet Supplies",
        "shoes": "Shoes & Handbags",
        "sports": "Sports, Fitness & Outdoors",
        "toys": "Toys & Games",
        "watches": "Watches",
    },
}

_CHART_DAYS = text(
    """
    SELECT query, page_type, count(DISTINCT captured_on) AS readings, max(captured_on) AS latest_on
    FROM marketplace_listing_snapshots
    WHERE marketplace = 'amazon' AND country = :country AND page_type IN ('bestseller', 'new_arrivals')
    GROUP BY query, page_type
    """
)

# Other sites' best-selling lists (the scraper's site_bestsellers; app/category_market.py reads them): query = the department code.
_SITE_DAYS = text(
    """
    SELECT query, marketplace, max(captured_on) AS latest_on
    FROM marketplace_listing_snapshots
    WHERE marketplace <> 'amazon' AND country = :country AND page_type = 'bestseller'
    GROUP BY query, marketplace
    """
)

_DAYS = text(
    """
    SELECT DISTINCT captured_on FROM marketplace_listing_snapshots
    WHERE marketplace = 'amazon' AND country = :country AND page_type = :page_type AND query = :query
    ORDER BY captured_on DESC LIMIT 60
    """
)

_ROWS = text(
    """
    SELECT captured_on, rank, product_id, title, price, currency, rating, rating_count, url, image_url
    FROM marketplace_listing_snapshots
    WHERE marketplace = 'amazon' AND country = :country AND page_type = :page_type AND query = :query AND captured_on = ANY(:days)
    ORDER BY captured_on DESC, rank
    """
).bindparams(bindparam("days", type_=ARRAY(Date)))

_PAGES = text(
    """
    SELECT DISTINCT ON (asin, captured_on) asin, captured_on, bsr, bsr_category, bought_past_month, mrp, seller
    FROM bestseller_product_snapshots
    WHERE country = :country AND asin = ANY(:asins) AND captured_on >= :since
    ORDER BY asin, captured_on DESC
    """
).bindparams(bindparam("asins", type_=ARRAY(String)))

_BOUGHT = text(
    """
    SELECT DISTINCT ON (asin) asin, bought_past_month
    FROM amazon_listing_snapshots
    WHERE asin = ANY(:asins) AND bought_past_month IS NOT NULL AND captured_on >= :since
    ORDER BY asin, captured_on DESC
    """
).bindparams(bindparam("asins", type_=ARRAY(String)))


class ChartCategory(BaseModel):
    path: str  # the chart code without its list ("kitchen", "fashion/1040658"): what /trending takes
    label: str
    latest_on: date  # the newest Best Sellers or New Releases reading
    readings: int  # Best Sellers readings so far; movement needs two at least COMPARE_DAYS apart
    has_best_sellers: bool
    has_new_releases: bool
    sites: list[str] = []  # other marketplaces with a best-selling list of this department (flipkart, target, ...), by name


class TrendingItem(BaseModel):
    rank: int
    asin: str
    title: str
    price: float | None
    currency: str
    rating: float | None
    reviews: int | None
    url: str
    image_url: str | None = None
    previous_rank: int | None = None
    rank_change: int | None = None
    places_per_week: float | None = None
    reviews_per_day: float | None = None
    new_on_chart: bool = False
    bought_past_month: int | None = None
    bsr: int | None = None
    bsr_category: str | None = None
    bsr_change: int | None = None
    mrp: float | None = None
    seller: str | None = None


class CategoryTrending(BaseModel):
    path: str
    label: str
    captured_on: date | None  # the newest Best Sellers reading; None when the chart has only New Releases so far
    previous_on: date | None  # the reading the movement is measured against; None until one is COMPARE_DAYS older
    best_sellers: list[TrendingItem]
    new_releases: list[TrendingItem]
    new_releases_on: date | None
    new_releases_previous_on: date | None = None  # New Releases movement is measured the same way, against its own older reading


def chart_path(query: str) -> tuple[str, str] | None:
    """'bestsellers/kitchen' -> ('bestsellers', 'kitchen'); a code of another list or shape -> None."""
    kind, _, path = query.partition("/")
    return (kind, path) if kind in PAGE_TYPES and _PATH.match(path) else None


def valid_path(path: str) -> bool:
    return bool(_PATH.match(path or ""))


def label_for(country: str, path: str) -> str:
    """The department's name for clients; a code not in LABELS reads as its words ("pet-supplies" -> "Pet supplies")."""
    known = LABELS.get(country, {}).get(path)
    if known:
        return known
    words = path.split("/", 1)[0].replace("-", " ")
    return words[:1].upper() + words[1:]


def build_categories(rows: list[Mapping[str, Any]], country: str, site_rows: list[Mapping[str, Any]] = ()) -> list[ChartCategory]:
    """Rows of _CHART_DAYS and _SITE_DAYS into one entry per department with at least one reading, by name."""
    by_path: dict[str, dict[str, Any]] = {}
    for row in site_rows:
        if not valid_path(row["query"]):
            continue
        entry = by_path.setdefault(row["query"], {"latest_on": row["latest_on"], "readings": 0, "best": False, "new": False})
        entry["latest_on"] = max(entry["latest_on"], row["latest_on"])
        entry.setdefault("sites", set()).add(row["marketplace"])
    for row in rows:
        parsed = chart_path(row["query"])
        if parsed is None:
            continue
        kind, path = parsed
        entry = by_path.setdefault(path, {"latest_on": row["latest_on"], "readings": 0, "best": False, "new": False})
        entry["latest_on"] = max(entry["latest_on"], row["latest_on"])
        if kind == BEST_SELLERS:
            entry["best"], entry["readings"] = True, row["readings"]
        else:
            entry["new"] = True
    out = [ChartCategory(path=path, label=label_for(country, path), latest_on=e["latest_on"], readings=e["readings"],
                         has_best_sellers=e["best"], has_new_releases=e["new"], sites=sorted(e.get("sites", ()))) for path, e in by_path.items()]
    return sorted(out, key=lambda c: (c.label.lower(), c.path))


def compared_day(days: list[date]) -> date | None:
    """The newest reading at least COMPARE_DAYS before the newest one (`days` newest first), or None."""
    if not days:
        return None
    return next((d for d in days[1:] if (days[0] - d).days >= COMPARE_DAYS), None)


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def _item(row: Mapping[str, Any], bought: Mapping[str, int]) -> TrendingItem:
    return TrendingItem(rank=row["rank"], asin=row["product_id"], title=row["title"], price=_number(row["price"]), currency=row["currency"],
                        rating=_number(row["rating"]), reviews=row["rating_count"], url=row["url"] or amazon_url(row["product_id"]),
                        image_url=row.get("image_url"), bought_past_month=bought.get(row["product_id"]))


def with_velocity(item: TrendingItem, before: Mapping[str, Any] | None, span_days: int) -> TrendingItem:
    """The item with its movement against `before` (its row in the compared reading, None = not on the chart then), `span_days` apart."""
    if before is None:
        return item.model_copy(update={"new_on_chart": True})
    change = before["rank"] - item.rank
    reviews_per_day = None
    if item.reviews is not None and before["rating_count"] is not None and item.reviews >= before["rating_count"]:
        reviews_per_day = round((item.reviews - before["rating_count"]) / span_days, 1)
    return item.model_copy(update={"previous_rank": before["rank"], "rank_change": change,
                                   "places_per_week": round(change * 7 / span_days, 1), "reviews_per_day": reviews_per_day})


def page_facts(pages: list[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """{asin: what its product page adds to a TrendingItem}: the newest page reading's facts, and bsr_change against the newest reading at
    least COMPARE_DAYS older that has a rank. `pages` = _PAGES rows, newest first per ASIN."""
    by_asin: dict[str, list[Mapping[str, Any]]] = {}
    for row in pages:
        by_asin.setdefault(row["asin"], []).append(row)
    out = {}
    for asin, rows in by_asin.items():
        newest = rows[0]
        older = next((r for r in rows[1:] if (newest["captured_on"] - r["captured_on"]).days >= COMPARE_DAYS and r["bsr"] is not None), None)
        change = older["bsr"] - newest["bsr"] if older is not None and newest["bsr"] is not None else None
        out[asin] = {"bsr": newest["bsr"], "bsr_category": newest["bsr_category"], "bsr_change": change, "mrp": _number(newest["mrp"]),
                     "seller": newest["seller"], "bought_past_month": newest["bought_past_month"]}
    return out


def with_page(item: TrendingItem, facts: Mapping[str, Any] | None) -> TrendingItem:
    """The item with its product page's facts; the page's "bought in past month" wins over a search snapshot's, being the product's own."""
    if not facts:
        return item
    update = {k: v for k, v in facts.items() if k != "bought_past_month"}
    if facts["bought_past_month"] is not None:
        update["bought_past_month"] = facts["bought_past_month"]
    return item.model_copy(update=update)


def chart_items(rows: list[Mapping[str, Any]], latest: date | None, previous: date | None, bought: Mapping[str, int]) -> list[TrendingItem]:
    """One chart's reading of `latest`, each product with its movement since `previous` (None = nothing to compare yet)."""
    before = {r["product_id"]: r for r in rows if r["captured_on"] == previous} if previous else {}
    items = []
    for row in (r for r in rows if r["captured_on"] == latest):
        item = _item(row, bought)
        items.append(with_velocity(item, before.get(row["product_id"]), (latest - previous).days) if previous else item)
    return items


def build_trending(path: str, label: str, best: tuple[list[Mapping[str, Any]], date | None, date | None],
                   new: tuple[list[Mapping[str, Any]], date | None, date | None], bought: Mapping[str, int]) -> CategoryTrending:
    """Both lists of a department, each as (rows, newest reading, compared reading)."""
    (best_rows, latest, previous), (new_rows, new_on, new_previous) = best, new
    return CategoryTrending(path=path, label=label, captured_on=latest, previous_on=previous, best_sellers=chart_items(best_rows, latest, previous, bought),
                            new_releases=chart_items(new_rows, new_on, new_previous, bought), new_releases_on=new_on,
                            new_releases_previous_on=new_previous)


async def chart_categories(db) -> list[ChartCategory]:
    """Every department of this market with Amazon chart readings or another site's best-selling list."""
    rows = (await db.execute(_CHART_DAYS, {"country": HOME.country})).mappings().all()
    site_rows = (await db.execute(_SITE_DAYS, {"country": HOME.country})).mappings().all()
    return build_categories([dict(r) for r in rows], HOME.country, [dict(r) for r in site_rows])


async def _days(db, page_type: str, query: str) -> list[date]:
    return list((await db.execute(_DAYS, {"country": HOME.country, "page_type": page_type, "query": query})).scalars().all())


async def _rows(db, page_type: str, query: str, days: list[date]) -> list[dict]:
    if not days:
        return []
    params = {"country": HOME.country, "page_type": page_type, "query": query, "days": days}
    return [dict(r) for r in (await db.execute(_ROWS, params)).mappings().all()]


async def _pages(db, asins: list[str], today: date) -> list[dict]:
    """The Best Sellers' product page readings of the last BOUGHT_DAYS days, newest first per ASIN (one a day)."""
    if not asins:
        return []
    params = {"country": HOME.country, "asins": asins, "since": today - timedelta(days=BOUGHT_DAYS)}
    return [dict(r) for r in (await db.execute(_PAGES, params)).mappings().all()]


async def _bought(db, asins: list[str], today: date) -> dict[str, int]:
    if not asins:
        return {}
    rows = await db.execute(_BOUGHT, {"asins": asins, "since": today - timedelta(days=BOUGHT_DAYS)})
    return {asin: bought for asin, bought in rows.all()}


async def category_trending(db, path: str, today: date) -> CategoryTrending | None:
    """One department's trending products, or None when it has no reading. Raises ValueError for a code that is not a chart path."""
    if not valid_path(path):
        raise ValueError(f"Not a chart category: {path!r}")
    best_query, new_query = f"{BEST_SELLERS}/{path}", f"{NEW_RELEASES}/{path}"
    best_days, new_days = await _days(db, "bestseller", best_query), await _days(db, "new_arrivals", new_query)
    if not best_days and not new_days:
        return None
    latest, previous = (best_days[0] if best_days else None), compared_day(best_days)
    new_on, new_previous = (new_days[0] if new_days else None), compared_day(new_days)
    best_rows = await _rows(db, "bestseller", best_query, [d for d in (latest, previous) if d])
    new_rows = await _rows(db, "new_arrivals", new_query, [d for d in (new_on, new_previous) if d])
    bought = await _bought(db, sorted({r["product_id"] for r in best_rows + new_rows}), today)
    trending = build_trending(path, label_for(HOME.country, path), (best_rows, latest, previous), (new_rows, new_on, new_previous), bought)
    facts = page_facts(await _pages(db, sorted({i.asin for i in trending.best_sellers}), today))
    return trending.model_copy(update={"best_sellers": [with_page(i, facts.get(i.asin)) for i in trending.best_sellers]})
