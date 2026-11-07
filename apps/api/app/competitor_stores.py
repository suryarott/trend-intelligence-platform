"""Competitor stores (Firecrawl phase 2): what the store snapshots say about a client's products.

The product scraper reads the approved stores (since 2026-11-06; before, the engine's own Firecrawl collector) and
apps/ingestion-engine app/connectors/scrape_feed.py writes one competitor_product_snapshots row per store product per read (about weekly). This module reads them for the client side:

- store_matches(): the store products whose titles hold most of a product's title words (closest_matches' word overlap, the way
  COMPETITOR_PRICING_PLAN D1 ranks Google Shopping offers), each with its previous read, for Product Detail and for the price events.
- store_events(): what changed for one matched product between two reads: a price drop of COMPETITOR_STORE_PRICE_DROP_PCT or more, out of
  stock, back in stock, or new at the store.
- seller_store(): the approved store a Google Shopping seller is ("Allbirds" -> allbirds.com), so a stock lookup for that seller's listing
  can come from the store's own page instead of a paid DataForSEO product_info call (app/tasks/stock_checks.py).
- store_week(): the "Competitor stores" card on the pricing overview: new products, biggest price moves and stockouts this week.

Snapshots and stores are platform-wide (a store is the same for every client); the client side only chooses which stores matter to it.
Advisory, like the rest of pricing: statements of what a store showed, never a price to set.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, timedelta

from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import CollectorScrapeTarget
from app.price_events import money
from app.pricing_markets import HOME
from app.price_position import _tokens, closest_matches

HISTORY_DAYS = 21  # a weekly read plus slack: the newest read and the one before it
WEEK = 7
_WORD = re.compile(r"[a-z0-9]+")


def _label(text_: str | None) -> str:
    return "".join(_WORD.findall((text_ or "").casefold()))


def seller_store(seller: str | None, stores: dict[str, str | None]) -> str | None:
    """The approved store domain a seller name is: the domain's name ("allbirds" of allbirds.com, "shop.gymshark.com" -> "gymshark") or
    the name a client typed for it, compared without spaces or punctuation. `stores`: domain -> suggested name."""
    name = _label(seller)
    if len(name) < 3:
        return None
    for domain, suggested in stores.items():
        labels = [p for p in domain.split(".")[:-1] if p not in ("www", "shop", "store", "us", "co")]
        if name in {_label(p) for p in labels} or (suggested and name == _label(suggested)):
            return domain
    return None


STORE_LISTINGS = 10  # listings sold by approved stores looked up per reading on top of the cheapest (free: the page is already read; this only bounds queries)


def store_listings(offers: list[dict], stores: dict[str, str | None], limit: int = STORE_LISTINGS) -> list[dict]:
    """The offers of a Google Shopping reading sold by an approved store, one per listing: [{listing_id, title, price, currency, seller}]."""
    out, seen = [], set()
    for offer in offers:
        listing = offer.get("listing_id")
        if listing and listing not in seen and seller_store(offer.get("seller"), stores):
            seen.add(listing)
            out.append({k: offer.get(k) for k in ("listing_id", "title", "price", "currency", "seller")})
    return out[:limit]


_STOREFRONT = {"official", "store", "shop", "online", "com"}


def listing_title(title: str | None, seller: str | None, domain: str) -> str:
    """A Google Shopping listing title without its seller's name and storefront words, to match against that seller's own store, whose titles
    never carry them ("Weekend Wash Throw Blanket Brooklinen Official Store" -> "Weekend Wash Throw Blanket"; live check 2026-10-26)."""
    drop = _STOREFRONT | {w for w in _WORD.findall((seller or "").casefold())} | {_label(p) for p in domain.split(".")}
    return " ".join(w for w in re.findall(r"\w+", title or "") if w.casefold() not in drop)


async def approved_stores(db: AsyncSession) -> dict[str, str | None]:
    rows = await db.execute(select(CollectorScrapeTarget.domain, CollectorScrapeTarget.suggested_name).where(CollectorScrapeTarget.status == "approved"))
    return dict(rows.all())


# Newest read of each store product sharing a word with the title, with the read before it. ponytail: a sequential scan of three weeks of
# snapshots per call (fine at tens of thousands of rows); add a GIN index on to_tsvector('simple', title) when that grows.
_MATCH_SQL = text("""
    SELECT * FROM (
        SELECT s.domain, s.product_key, s.url, s.title, s.price, s.compare_at_price, s.currency, s.availability, s.image_url, s.captured_on,
               lag(s.price) OVER w AS previous_price, lag(s.availability) OVER w AS previous_availability, lag(s.captured_on) OVER w AS previous_on,
               row_number() OVER (PARTITION BY s.domain, s.product_key ORDER BY s.captured_on DESC) AS newest,
               NOT EXISTS (SELECT 1 FROM competitor_product_snapshots o WHERE o.domain = s.domain AND o.product_key = s.product_key AND o.captured_on < :since)
                   AND EXISTS (SELECT 1 FROM collector_scrape_targets t WHERE t.domain = s.domain AND t.catalogue_complete) AS maybe_new
        FROM competitor_product_snapshots s
        WHERE s.captured_on >= :since AND s.domain = ANY(:domains) AND to_tsvector('simple', coalesce(s.title, '')) @@ to_tsquery('simple', :words)
        WINDOW w AS (PARTITION BY s.domain, s.product_key ORDER BY s.captured_on)
    ) x WHERE newest = 1
""").bindparams(bindparam("domains"))


async def store_matches(db: AsyncSession, title: str, domains: list[str] | None = None, limit: int = 5, today: date | None = None,
                        min_match: float | None = None) -> list[dict]:
    """The approved stores' products closest to `title`, best first, each a dict with `match` (share of the title's words, 0..1), the newest
    read's price and stock, and the previous read's (`previous_price`, `previous_availability`, `previous_on`; None after one read)."""
    words = sorted({w for t in _tokens(title) for w in _WORD.findall(t)})
    domains = domains if domains is not None else list(await approved_stores(db))
    if not words or not domains:
        return []
    since = (today or date.today()) - timedelta(days=HISTORY_DAYS)
    rows = [dict(r._mapping) for r in await db.execute(_MATCH_SQL, {"since": since, "domains": domains, "words": " | ".join(words)})]
    floor = settings.competitor_store_match_min if min_match is None else min_match
    return [m for m in closest_matches(title, rows, k=limit) if m["match"] >= floor]


def reading_id(match: dict) -> uuid.UUID:
    """A price event's reading for a store reading (price_events.reading_id is NOT NULL and unique per product and kind)."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"store:{match['domain']}|{match['product_key']}|{match['captured_on']}")


def _out(value: str | None) -> bool:
    return value == "out_of_stock"


def store_events(match: dict, new_within_days: int = WEEK, today: date | None = None) -> list[dict]:
    """Events for one matched store product from its newest read and the one before it: [{kind, headline, details}]."""
    where = match["domain"]
    title = match.get("title") or "a product"
    currency = match.get("currency") or HOME.currency  # a Shopify store's product list has no currency: the market's
    price = money(float(match["price"]), currency) if match.get("price") is not None else None
    details = {"source": "firecrawl", "store": where, "url": match.get("url"), "title": title, "captured_on": str(match["captured_on"]),
               "price": float(match["price"]) if match.get("price") is not None else None, "match": match.get("match")}
    found = []
    before = match.get("previous_price")
    if before is not None and match.get("price") is not None and float(before) > 0:
        drop = (float(before) - float(match["price"])) / float(before) * 100
        if drop >= settings.competitor_store_price_drop_pct:
            found.append({"kind": "competitor_price_drop", "headline": f"{where} cut “{title}” by {drop:.0f}%, from "
                          f"{money(float(before), currency)} to {price}.", "details": {**details, "previous_price": float(before), "drop_pct": round(drop, 1)}})
    was = match.get("previous_availability")
    if was is not None and _out(match.get("availability")) and not _out(was) and was != "unknown":
        found.append({"kind": "competitor_out_of_stock", "headline": f"{where} is out of stock of “{title}”; in stock on {match['previous_on']}.",
                      "details": {**details, "sellers": [where], "listing_title": title, "in_stock_on": str(match["previous_on"])}})
    if was is not None and _out(was) and match.get("availability") == "in_stock":
        found.append({"kind": "competitor_back_in_stock", "headline": f"{where} has “{title}” back in stock{f' at {price}' if price else ''}.", "details": details})
    if match.get("maybe_new") and match.get("previous_on") is None and match["captured_on"] >= (today or date.today()) - timedelta(days=new_within_days):
        found.append({"kind": "new_competitor_product", "headline": f"New at {where}: “{title}”{f' at {price}' if price else ''}.", "details": details})
    return found


_WEEK_SQL = text("""
    SELECT * FROM (
        SELECT s.domain, s.product_key, s.url, s.title, s.price, s.currency, s.availability, s.captured_on,
               lag(s.price) OVER w AS previous_price, lag(s.availability) OVER w AS previous_availability, lag(s.captured_on) OVER w AS previous_on,
               row_number() OVER (PARTITION BY s.domain, s.product_key ORDER BY s.captured_on DESC) AS newest
        FROM competitor_product_snapshots s
        WHERE s.captured_on >= :history AND s.domain = ANY(:domains)
        WINDOW w AS (PARTITION BY s.domain, s.product_key ORDER BY s.captured_on)
    ) x WHERE newest = 1 AND captured_on >= :week
""").bindparams(bindparam("domains"))


async def store_week(db: AsyncSession, domains: list[str], today: date | None = None, limit: int = 5) -> dict:
    """This week at these stores: new products (from the "new at" signals, which only complete catalogue reads make), the biggest price
    moves between a product's last two reads, and products that went out of stock. Each list best first, at most `limit`."""
    today = today or date.today()
    empty = {"stores": domains, "new_products": [], "price_moves": [], "stockouts": []}
    if not domains:
        return empty
    rows = [dict(r._mapping) for r in await db.execute(_WEEK_SQL, {"history": today - timedelta(days=HISTORY_DAYS), "week": today - timedelta(days=WEEK), "domains": domains})]
    moves, stockouts = [], []
    for r in rows:
        item = {k: (float(v) if k in ("price", "previous_price") and v is not None else v) for k, v in r.items() if k != "newest"}
        if r["previous_price"] is not None and r["price"] is not None and float(r["previous_price"]) > 0 and r["price"] != r["previous_price"]:
            moves.append({**item, "change_pct": round((float(r["price"]) - float(r["previous_price"])) / float(r["previous_price"]) * 100, 1)})
        if _out(r["availability"]) and r["previous_availability"] == "in_stock":
            stockouts.append(item)
    moves.sort(key=lambda m: -abs(m["change_pct"]))
    signals = await db.execute(text("""
        SELECT query AS domain, url, raw_text, metrics, ingested_at FROM raw_signals
        WHERE source = 'firecrawl_store' AND query = ANY(:domains) AND ingested_at >= :week ORDER BY ingested_at DESC LIMIT :limit
    """).bindparams(bindparam("domains")), {"domains": domains, "week": today - timedelta(days=WEEK), "limit": limit})
    new = [{"domain": s.domain, "url": s.url, "title": re.sub(r"^New at [^:]+: ", "", s.raw_text or ""),
            "price": (s.metrics or {}).get("price"), "seen_on": s.ingested_at.date().isoformat()} for s in signals]
    return {"stores": domains, "new_products": new, "price_moves": moves[:limit], "stockouts": stockouts[:limit]}
