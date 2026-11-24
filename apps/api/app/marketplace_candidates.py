"""Upside candidates from the other marketplaces of the server's market (marketplace_listing_snapshots, migration 0094): what sells on
Walmart, eBay, Etsy and Wayfair (US) or Flipkart, Ajio, Nykaa and Croma (India), and the Amazon charts the product scraper reads
(Amazon.in's are the only India charts we have). app/upside.py scores them beside the Amazon candidates.

Which rows belong to a client: a search row whose phrase is one of the client's market ideas, or a list page row (category, best-seller,
new arrivals) whose title names one of them (upside.phrase_in_title, the rule chart products already use). Amazon search rows are left
out: the ingestion engine's own Amazon search (amazon_listing_snapshots) already covers them, with Amazon's monthly sales figure.

Identity: an Amazon row keeps its ASIN, so it merges with the Amazon candidate of the same product; any other row is
"<marketplace>:<product id>", unique across marketplaces (the upside item's `asin` and the weekly pick's key).

Measurements (no marketplace but Amazon shows monthly sales): rating count gained a day, and on a list page its place and the places it
climbed since a read MIN_GAP_DAYS+ earlier, read as the chart measurements. Pure functions on plain rows, tested without a database;
load_rows() is the one query.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, or_, select

from app.models import MarketplaceListingSnapshot

LIST_PAGES = ("category", "bestseller", "new_arrivals")
SEARCH = "search"


@dataclass(frozen=True)
class Row:
    marketplace: str
    page_type: str
    query: str
    captured_on: date
    rank: int
    product_id: str
    title: str
    price: float | None
    rating_count: int | None
    url: str
    image_url: str | None


def key(marketplace: str, product_id: str) -> str:
    """The candidate's id: an Amazon ASIN as it is (it merges with the Amazon candidate), any other product as <marketplace>:<id>."""
    if not marketplace or not product_id:
        raise ValueError(f"a marketplace row needs a marketplace and a product id: {marketplace!r}, {product_id!r}")
    return product_id if marketplace == "amazon" else f"{marketplace}:{product_id}"


def list_label(marketplace: str, query: str) -> str:
    return f"{marketplace.capitalize()} · {query}"


def candidates(rows: list[Row], ideas: set[str], min_gap_days: int, phrase_in_title) -> dict[str, dict]:
    """{key: fields} for the rows that belong to the client's market ideas (module docstring). `phrase_in_title(title, phrases)` is
    upside.phrase_in_title, passed in so this module needs nothing from upside."""
    list_days: dict[tuple[str, str], set[date]] = {}
    by_listing: dict[tuple[str, str], list[Row]] = {}
    for r in rows:
        list_days.setdefault((r.marketplace, r.query), set()).add(r.captured_on)
        by_listing.setdefault((r.marketplace, r.product_id), []).append(r)
    out: dict[str, dict] = {}
    for (marketplace, product_id), listing in by_listing.items():
        newest_day = max(r.captured_on for r in listing)
        newest = [r for r in listing if r.captured_on == newest_day]
        searched = [r for r in newest if r.page_type == SEARCH and r.query in ideas]
        listed = sorted((r for r in newest if r.page_type in LIST_PAGES), key=lambda r: r.rank)
        best = min(searched, key=lambda r: r.rank) if searched else (listed[0] if listed else None)
        if best is None:
            continue
        phrase = best.query if searched else phrase_in_title(best.title, ideas)
        if phrase is None:
            continue  # a list page product that names none of the client's ideas: not their market
        c = {"marketplace": marketplace, "title": best.title, "price": best.price, "image_url": best.image_url, "url": best.url,
             "phrase": phrase, "reviews": best.rating_count, "reviews_per_day": None, "chart": None, "chart_rank": None,
             "chart_change": None, "new_on_chart": False, "list": None}
        earlier = [r for r in listing if (newest_day - r.captured_on).days >= min_gap_days]
        if earlier and best.rating_count is not None:
            before = max((r for r in earlier if r.rating_count is not None), key=lambda r: r.captured_on, default=None)
            if before is not None:
                c["reviews_per_day"] = round((best.rating_count - before.rating_count) / (newest_day - before.captured_on).days, 1)
        if listed:
            top = listed[0]
            c.update(chart=list_label(marketplace, top.query), chart_rank=top.rank, list=(marketplace, top.query))
            before = max((r for r in earlier if r.page_type == top.page_type and r.query == top.query), key=lambda r: r.captured_on, default=None)
            if before is not None:
                c["chart_change"] = before.rank - top.rank
            else:  # new on the list: the list was read min_gap_days+ earlier and this product was not on it
                c["new_on_chart"] = any((newest_day - d).days >= min_gap_days for d in list_days[(marketplace, top.query)])
        out[key(marketplace, product_id)] = c
    return out


async def load_rows(db, country: str, ideas: set[str], since: date) -> list[Row]:
    """The country's list page rows and its non-Amazon search rows for the client's ideas, read since `since`."""
    if not ideas:
        return []
    m = MarketplaceListingSnapshot
    found = (await db.execute(select(
        m.marketplace, m.page_type, m.query, m.captured_on, m.rank, m.product_id, m.title, m.price, m.rating_count, m.url, m.image_url,
    ).where(m.country == country, m.captured_on >= since, or_(
        m.page_type.in_(LIST_PAGES), and_(m.page_type == SEARCH, m.marketplace != "amazon", m.query.in_(sorted(ideas))),
    )))).all()
    return [Row(marketplace=r.marketplace, page_type=r.page_type, query=r.query, captured_on=r.captured_on, rank=r.rank,
                product_id=r.product_id, title=r.title, price=None if r.price is None else float(r.price), rating_count=r.rating_count,
                url=r.url, image_url=r.image_url) for r in found]


async def fresh_list_places(db, country: str, since: date) -> tuple[dict[str, int], set[str]]:
    """For the 28-day check: each product's best place on the newest read (since `since`) of every list page of `country`, by candidate
    key, and the marketplaces with such a read (on those, a product with no place has left the lists; elsewhere nothing is known)."""
    m = MarketplaceListingSnapshot
    found = (await db.execute(select(m.marketplace, m.query, m.captured_on, m.product_id, m.rank)
                              .where(m.country == country, m.page_type.in_(LIST_PAGES), m.captured_on >= since))).all()
    newest: dict[tuple[str, str], date] = {}
    for r in found:
        newest[(r.marketplace, r.query)] = max(newest.get((r.marketplace, r.query), r.captured_on), r.captured_on)
    places: dict[str, int] = {}
    for r in found:
        if newest[(r.marketplace, r.query)] == r.captured_on:
            k = key(r.marketplace, r.product_id)
            places[k] = min(places.get(k, r.rank), r.rank)
    return places, {marketplace for marketplace, _ in newest}
