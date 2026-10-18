"""Best sellers in the client's market: the Amazon US Best Sellers charts of the industries a client chose, each product with how its rank
moved since the previous snapshot (migration 0068; collected about weekly by apps/ingestion-engine app/connectors/amazon_bestsellers.py).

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
    rows = (await db.execute(_NEWEST_TWO, {"marketplace": MARKETPLACE, "industries": industries})).mappings().all()
    return build_charts([dict(r) for r in rows], industries)
