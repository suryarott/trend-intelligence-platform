"""Best sellers in the client's market: the Amazon Best Sellers charts of the industries a client chose (amazon.com for US, amazon.in for IN),
each product with how its rank moved since a snapshot about a week older.

Source: the product scraper's daily chart readings (marketplace_listing_snapshots, page_type 'bestseller', source 'scraper'), both markets,
free. A chart's previous snapshot is its newest reading at least COMPARE_DAYS older, so a climb means the same as it did with the weekly
Apify snapshots this replaced. The Apify charts (amazon_bestseller_snapshots, migration 0068, US only, no longer collected) are read only
for an industry the scraper has no chart for.

The charts are the same for every client, so nothing is stored per client; the industries decide which charts a client sees. Rank is Amazon's own
and the only popularity figure (no sales numbers). "Rising" is worked out here from two snapshots: a product that climbed, or that is on the chart
now and was not in the previous snapshot (`new_on_chart`). With one snapshot there is nothing to compare, so those fields stay empty rather than
guessing.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Mapping

from pydantic import BaseModel
from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

from app.config import settings
from app.pricing_markets import HOME

MARKETPLACE = HOME.amazon_domain.split("amazon.", 1)[1]  # the snapshots' marketplace: "com", "in"; another market's charts never show


def amazon_url(asin: str) -> str:
    """The listing's page on this server's Amazon site (every product link the API returns)."""
    return f"https://{HOME.amazon_domain}/dp/{asin}"

# The two newest snapshot days of every chart (n = 1 is the latest, n = 2 the one before it), for the chosen industries (none chosen = all).
_NEWEST_TWO = text(
    """
    WITH days AS (
        SELECT list_key, captured_on, dense_rank() OVER (PARTITION BY list_key ORDER BY captured_on DESC) AS n
        FROM (SELECT DISTINCT list_key, captured_on FROM amazon_bestseller_snapshots WHERE marketplace = :marketplace) d
    )
    SELECT s.list_key, s.list_label, s.industry, s.captured_on, d.n, s.rank, s.asin, s.title, s.price, s.rating, s.reviews, s.image_url
    FROM amazon_bestseller_snapshots s
    JOIN days d ON d.list_key = s.list_key AND d.captured_on = s.captured_on
    WHERE d.n <= 2 AND s.marketplace = :marketplace AND (cardinality(:industries) = 0 OR s.industry = ANY(:industries))
    ORDER BY s.list_key, d.n, s.rank
    """
).bindparams(bindparam("industries", type_=ARRAY(String)))


COMPARE_DAYS = 6  # a chart's previous snapshot is its newest reading at least this many days before the latest (the old weekly cadence)
# The industry each scraper Best Sellers chart belongs to, per market (the chart codes of the scraper's config/amazon_charts_watchlist.csv).
CHART_INDUSTRIES: dict[str, dict[str, str]] = {
    "US": {
        "bestsellers/sporting-goods/3408271": "Fitness & Gym Equipment",
        "bestsellers/hpc/3764441": "Health & Nutritional Supplements",
        "bestsellers/hpc": "Health & Nutritional Supplements",
        "bestsellers/sporting-goods": "Outdoor & Sporting Equipment",
        "bestsellers/fashion/1040658": "Apparel & Footwear",
        "bestsellers/fashion/1040660": "Apparel & Footwear",
        "bestsellers/fashion/679255011": "Apparel & Footwear",
        "bestsellers/fashion/679337011": "Apparel & Footwear",
        "bestsellers/electronics": "Consumer Electronics",
        "bestsellers/home-garden": "Home Goods & Furniture",
        "bestsellers/kitchen": "Home Goods & Furniture",
        "bestsellers/beauty": "Beauty & Personal Care",
        "bestsellers/pet-supplies": "Pet Supplies",
        "bestsellers/pet-supplies/2975312011": "Pet Supplies",
        "bestsellers/grocery": "Food & Beverage",
        "bestsellers/toys-and-games": "Toys & Games",
        "bestsellers/baby-products": "Baby & Kids Products",
        "bestsellers/fashion/7192394011": "Jewelry & Accessories",
        "bestsellers/automotive": "Automotive & Motorcycle",
        "bestsellers/office-products": "Office & Business Supplies",
        "bestsellers/fashion/9479199011": "Travel & Luggage",
        "bestsellers/hi": "Tools & Home Improvement",
        "bestsellers/arts-crafts": "Arts, Crafts & Hobbies",
    },
    "IN": {
        "bestsellers/sports": "Fitness & Gym Equipment",
        "bestsellers/hpc": "Health & Nutritional Supplements",
        "bestsellers/garden": "Outdoor & Sporting Equipment",
        "bestsellers/apparel": "Apparel & Footwear",
        "bestsellers/shoes": "Apparel & Footwear",
        "bestsellers/electronics": "Consumer Electronics",
        "bestsellers/computers": "Consumer Electronics",
        "bestsellers/kitchen": "Home Goods & Furniture",
        "bestsellers/beauty": "Beauty & Personal Care",
        "bestsellers/pet-supplies": "Pet Supplies",
        "bestsellers/grocery": "Food & Beverage",
        "bestsellers/toys": "Toys & Games",
        "bestsellers/baby": "Baby & Kids Products",
        "bestsellers/jewelry": "Jewelry & Accessories",
        "bestsellers/watches": "Jewelry & Accessories",
        "bestsellers/automotive": "Automotive & Motorcycle",
        "bestsellers/office": "Office & Business Supplies",
        "bestsellers/luggage": "Travel & Luggage",
        "bestsellers/home-improvement": "Tools & Home Improvement",
    },
}

# Per scraper chart of the market: its latest reading (n = 1) and its newest reading COMPARE_DAYS+ older (n = 2), every product on each.
_SCRAPER_TWO = text(
    """
    WITH chart AS (
        SELECT * FROM marketplace_listing_snapshots
        WHERE marketplace = 'amazon' AND source = 'scraper' AND page_type = 'bestseller' AND country = :country AND query = ANY(:queries)
    ), latest AS (
        SELECT query, max(captured_on) AS day FROM chart GROUP BY query
    ), previous AS (
        SELECT c.query, max(c.captured_on) AS day FROM chart c JOIN latest l ON l.query = c.query
        WHERE c.captured_on <= l.day - CAST(:gap AS integer) GROUP BY c.query
    )
    SELECT c.query AS list_key, c.captured_on, CASE WHEN c.captured_on = l.day THEN 1 ELSE 2 END AS n, c.rank, c.product_id AS asin, c.title,
           c.price, c.rating, c.rating_count AS reviews, c.image_url
    FROM chart c JOIN latest l ON l.query = c.query LEFT JOIN previous p ON p.query = c.query
    WHERE c.captured_on = l.day OR c.captured_on = p.day
    ORDER BY c.query, n, c.rank
    """
).bindparams(bindparam("queries", type_=ARRAY(String)))


def scraper_chart_keys(country: str, industries: list[str]) -> dict[str, str]:
    """{chart code: industry} of the scraper charts of `country` in `industries` (all of them when the list is empty)."""
    charts = CHART_INDUSTRIES.get(country, {})
    return {key: industry for key, industry in charts.items() if not industries or industry in industries}


def label_scraper_rows(rows: list[Mapping[str, Any]], country: str, keys: Mapping[str, str]) -> list[dict]:
    """Scraper chart rows as _NEWEST_TWO rows: the chart's department name and its industry added."""
    from app.category_charts import label_for  # here, not at the top: category_charts imports amazon_url from this module

    return [{**row, "list_label": label_for(country, row["list_key"].partition("/")[2]), "industry": keys[row["list_key"]]}
            for row in rows if row["list_key"] in keys]


def without_covered_industries(apify_rows: list[Mapping[str, Any]], scraper_rows: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The Apify rows of the industries no scraper chart covers: the scraper's charts win wherever both exist."""
    covered = {row["industry"] for row in scraper_rows}
    return [row for row in apify_rows if row["industry"] not in covered]


class BestSellerOut(BaseModel):
    rank: int
    previous_rank: int | None  # its place in the previous snapshot; empty when it was not there or there is no previous snapshot
    change: int | None  # places climbed (previous rank minus rank): positive = climbing, negative = falling
    new_on_chart: bool  # on the chart now, not in the previous snapshot
    previous_price: float | None = None  # its price in the previous snapshot (the Deals page reads price cuts from it)
    asin: str
    title: str
    price: float | None
    rating: float | None
    reviews: int | None
    url: str
    image_url: str | None = None


class ChartOut(BaseModel):
    industry: str
    label: str
    list_key: str
    captured_on: date
    previous_on: date | None  # the snapshot the changes are measured against; empty until a second snapshot exists
    items: list[BestSellerOut]


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def build_charts(rows: list[Mapping[str, Any]], industries: list[str]) -> list[ChartOut]:
    """Rows of _NEWEST_TWO into charts, the client's industries first in the order it chose them, then by chart name."""
    by_chart: dict[str, dict[str, Any]] = {}
    for row in rows:
        chart = by_chart.setdefault(row["list_key"], {"label": row["list_label"], "industry": row["industry"], "latest": [], "previous": {}, "latest_on": None, "previous_on": None})
        if row["n"] == 1:
            chart["latest"].append(row)
            chart["latest_on"] = row["captured_on"]
        else:
            chart["previous"][row["asin"]] = row
            chart["previous_on"] = row["captured_on"]
    order = {name: i for i, name in enumerate(industries)}
    out: list[ChartOut] = []
    for list_key, c in by_chart.items():
        compared = c["previous_on"] is not None
        items = []
        for row in sorted(c["latest"], key=lambda r: r["rank"]):
            prev = c["previous"].get(row["asin"])
            before = prev["rank"] if prev else None
            items.append(BestSellerOut(
                rank=row["rank"], previous_rank=before, change=None if before is None else before - row["rank"], new_on_chart=compared and before is None,
                previous_price=_number(prev["price"]) if prev else None,
                asin=row["asin"], title=row["title"], price=_number(row["price"]), rating=_number(row["rating"]), reviews=row["reviews"],
                url=amazon_url(row["asin"]), image_url=row.get("image_url"),
            ))
        out.append(ChartOut(industry=c["industry"], label=c["label"], list_key=list_key, captured_on=c["latest_on"], previous_on=c["previous_on"], items=items))
    return sorted(out, key=lambda c: (order.get(c.industry, len(order)), c.industry, c.label))


async def charts_for(db, industries: list[str]) -> list[ChartOut]:
    """The charts of `industries` (all of them when the list is empty). Public data: any session can read it."""
    country = settings.market
    keys = scraper_chart_keys(country, industries)
    scraped = (await db.execute(_SCRAPER_TWO, {"country": country, "queries": sorted(keys), "gap": COMPARE_DAYS})).mappings().all() if keys else []
    scraper_rows = label_scraper_rows([dict(r) for r in scraped], country, keys)
    apify = (await db.execute(_NEWEST_TWO, {"marketplace": MARKETPLACE, "industries": industries})).mappings().all()
    return build_charts(scraper_rows + without_covered_industries([dict(r) for r in apify], scraper_rows), industries)
