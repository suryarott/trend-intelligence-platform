"""Supplier offers and social accounts: what the product scraper read on AliExpress and Alibaba for a phrase, with the supplier facts of
migration 0121 (`marketplace_listing_snapshots.facts`), and the public brand accounts it follows (`social_account_snapshots`,
`social_post_snapshots`).

The listing rows are shared by every client of the market and their `query` can be another client's product, so the caller passes only the
signed-in client's own phrases. Each site is read about weekly: per phrase and site, the newest day inside WINDOW_DAYS is shown.
"""

from __future__ import annotations

from datetime import date, timedelta

from pydantic import BaseModel
from sqlalchemy import String, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY

WINDOW_DAYS = 21  # the sites are read weekly: two missed reads still show the last one
OFFERS_PER_SITE = 12
SITES = ["alibaba", "aliexpress"]
SOCIAL_DAYS = 14
GROWTH_DAYS = 7  # followers are compared with a reading at least this much older
POSTS = 3


class SupplierOffer(BaseModel):
    site: str
    title: str
    url: str
    image_url: str | None
    supplier: str | None
    price: float
    price_max: float | None
    currency: str
    rating: float | None
    min_order: float | None
    order_unit: str | None
    sold_count: int | None
    supplier_years: float | None
    supplier_country: str | None
    reorder_rate_pct: float | None
    verified_supplier: bool | None
    read_on: date


class SocialPost(BaseModel):
    title: str
    url: str
    views: int | None
    posted_on: date | None


class SocialAccount(BaseModel):
    account: str
    platform: str
    handle: str
    title: str
    url: str
    image_url: str | None
    verified: bool | None
    followers: int | None
    followers_gained: int | None  # since the newest reading at least GROWTH_DAYS older; None without one
    gained_since: date | None
    read_on: date
    posts: list[SocialPost]


_OFFERS = text(
    """
    WITH newest AS (
        SELECT marketplace, query, max(captured_on) AS day FROM marketplace_listing_snapshots
        WHERE country = :country AND marketplace = ANY(:sites) AND query = ANY(:phrases) AND captured_on >= :since AND page_type = 'search'
        GROUP BY marketplace, query
    ), ranked AS (
        SELECT s.*, row_number() OVER (PARTITION BY s.marketplace, s.query ORDER BY s.rank) AS place
        FROM newest n JOIN marketplace_listing_snapshots s
          ON s.country = :country AND s.marketplace = n.marketplace AND s.query = n.query AND s.captured_on = n.day AND s.page_type = 'search'
    )
    SELECT query, marketplace, title, url, image_url, seller, price, currency, rating, facts, captured_on FROM ranked
    WHERE place <= :per_site ORDER BY query, marketplace, place
    """
).bindparams(bindparam("phrases", type_=ARRAY(String)), bindparam("sites", type_=ARRAY(String)))


def _number(value) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _text(value) -> str | None:
    return value.strip()[:120] or None if isinstance(value, str) else None


async def supplier_offers(db, phrases: set[str], country: str, today: date) -> dict[str, list[SupplierOffer]]:
    """{phrase: offers} from each site's newest reading of the phrase in the window; a phrase nothing was read for is left out."""
    if not phrases:
        return {}
    rows = (await db.execute(_OFFERS, {"country": country, "sites": SITES, "phrases": sorted(phrases), "since": today - timedelta(days=WINDOW_DAYS),
                                       "per_site": OFFERS_PER_SITE})).mappings().all()
    out: dict[str, list[SupplierOffer]] = {}
    for r in rows:
        f = r["facts"] or {}
        sold = _number(f.get("sold_count"))
        out.setdefault(r["query"], []).append(SupplierOffer(
            site=r["marketplace"], title=r["title"], url=r["url"], image_url=r["image_url"], supplier=r["seller"], price=r["price"],
            price_max=_number(f.get("price_max")), currency=r["currency"], rating=r["rating"], min_order=_number(f.get("min_order")),
            order_unit=_text(f.get("order_unit")), sold_count=int(sold) if sold is not None else None,
            supplier_years=_number(f.get("supplier_years")), supplier_country=_text(f.get("supplier_country")),
            reorder_rate_pct=_number(f.get("reorder_rate_pct")),
            verified_supplier=f["verified_supplier"] if isinstance(f.get("verified_supplier"), bool) else None, read_on=r["captured_on"]))
    return out


_ACCOUNTS = text(
    """
    SELECT DISTINCT ON (a.account) a.*, b.followers AS followers_before, b.captured_on AS before_on
    FROM social_account_snapshots a
    LEFT JOIN LATERAL (
        SELECT followers, captured_on FROM social_account_snapshots o
        WHERE o.account = a.account AND o.captured_on <= a.captured_on - CAST(:gap AS integer) AND o.followers IS NOT NULL
        ORDER BY o.captured_on DESC LIMIT 1
    ) b ON true
    WHERE a.captured_on >= :since ORDER BY a.account, a.captured_on DESC
    """
)
_POSTS = text(
    """
    SELECT account, title, url, views, posted_on FROM (
        SELECT DISTINCT ON (post_id) * FROM social_post_snapshots WHERE captured_on >= :since ORDER BY post_id, captured_on DESC
    ) p ORDER BY account, posted_on DESC NULLS LAST, views DESC NULLS LAST
    """
)


async def social_accounts(db, today: date) -> list[SocialAccount]:
    """Every followed account read in the window, most followers first, with its newest posts."""
    since = {"since": today - timedelta(days=SOCIAL_DAYS)}
    posts: dict[str, list[SocialPost]] = {}
    for p in (await db.execute(_POSTS, since)).mappings():
        mine = posts.setdefault(p["account"], [])
        if len(mine) < POSTS:
            mine.append(SocialPost(title=p["title"], url=p["url"], views=p["views"], posted_on=p["posted_on"]))
    out = []
    for r in (await db.execute(_ACCOUNTS, {**since, "gap": GROWTH_DAYS})).mappings():
        gained = r["followers"] - r["followers_before"] if None not in (r["followers"], r["followers_before"]) else None
        out.append(SocialAccount(
            account=r["account"], platform=r["platform"], handle=r["handle"], title=r["title"], url=r["url"], image_url=r["image_url"],
            verified=r["verified"], followers=r["followers"], followers_gained=gained, gained_since=r["before_on"] if gained is not None else None,
            read_on=r["captured_on"], posts=posts.get(r["account"], [])))
    return sorted(out, key=lambda a: -(a.followers or 0))
