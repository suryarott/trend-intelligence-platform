"""The product scraper's daily feed (repo suryarott/product-scraper, docs/FEED_SCHEMA.md there): days it has published to
s3://<bucket>/scrape/<source>/dt=<day>/ as part-0000.jsonl.gz + manifest.json, then _SUCCESS when the day is complete.

A day is read only after its _SUCCESS, and a part only when its sha256 matches the manifest. Where each row lands (owner
decision 2026-11-02, the scraper's UPSCALE_PLAN.md D4):

  posts, search terms (YouTube, Pinterest)  -> staged_raw_signals -> raw_signals (trend clustering)
  the daily signals file (price drops, rank climbs, new on chart, ...) -> staged_raw_signals, one short sentence each
  Amazon chart entries                      -> marketplace_listing_snapshots (page_type new_arrivals / bestseller)
  keyword search results (`search`)         -> marketplace_listing_snapshots (page_type search, marketplace = the site's name,
                                               query = the keyword); their price drops and stock-outs come in the signals file
  Amazon search results (feed v5)           -> also amazon_listing_snapshots (organic ones) and amazon_sponsored_snapshots (ads),
                                               and from v11 amazon_related_searches (Amazon's related searches),
                                               the tables DataForSEO's Amazon search fills (connectors/amazon_products.py), with
                                               phrase = the keyword: run_amazon_snapshots then skips a phrase the scraper read
                                               in the last amazon_refresh_days
  product-crawl rows                        -> not read: they stay in S3 (that table needs a rank, the crawl has none)
  other sites' best-selling lists (`site_bestsellers`) -> marketplace_listing_snapshots (page_type bestseller, marketplace = the
                                               site's name, query = the department code, e.g. `kitchen`); app/category_market.py reads them
  Best Sellers product pages (`amazon_products`, feed v7) -> bestseller_product_snapshots (Best Sellers Rank, bought past month,
                                               MRP, seller), one row per ASIN per day; app/category_charts.py reads them
  Meta ad counts (`meta_ads`, feed v6)     -> meta_ad_counts (active ads per keyword, country and day); read before the paid
                                               brand search, which skips a phrase counted at 0 (app/tasks.py run_meta_ads);
                                               the top ads of the first keywords (feed v8) -> meta_top_ads
  AliExpress and Alibaba results (feed v9)  -> their supplier facts stay on the marketplace_listing_snapshots row (`facts`)
  social accounts (`social_profiles`, v10)  -> social_account_snapshots and social_post_snapshots, on both servers: the page is the
                                               same everywhere and is read once. Never raw signals: a brand's own posts are not mentions
  competitor store products (`stores`)      -> competitor_product_snapshots, "New at <store>" signals (source firecrawl_store),
                                               and each store's read outcome onto its collector_scrape_targets row (Admin -> Stores)

Each server reads its own market's rows: a record's `market` (feed schema v3, signals v2; `us` or `in`) must match MARKET,
and a record from before v3 has none and counts as `us`. Staged source names are `scrape_<scraper source>`; each has an Admin -> Sources row (migration 0096) and is skipped while an
admin has it off (chart snapshots too). Re-reading a day adds nothing: staged rows are unique per (source, external_id),
snapshots per capture. ponytail: staged rows take the database's scraped_at (when we staged them, the same day or a day or
two after the reading); the reading's own time is in the external_id's day and in collector_run_id.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import logging
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from app.config import settings
from app.connectors.amazon_products import ASIN, deal_labels, image_link, parse_related

logger = logging.getLogger(__name__)

CHART_PAGE_TYPES = {"new-releases": "new_arrivals", "bestsellers": "bestseller"}  # Movers & Shakers is blocked: never published
# The scraper's sources whose rows can reach the platform, as Admin -> Sources names (apps/api app/ingestion/sources.py).
# firecrawl_store: the "New at <store>" signals from the scraper's `stores` reads keep the name they had when this engine read the
# stores through Firecrawl itself (moved to the scraper 2026-11-06), so their history and Admin -> Sources row carry on.
NEW_AT_SOURCE = "firecrawl_store"
STAGED_SOURCES = ("scrape_generic_product", "scrape_amazon_charts", "scrape_youtube_search", "scrape_pinterest_trends",
                  "scrape_search", "scrape_amazon_products", "scrape_meta_ads", "scrape_site_bestsellers", "scrape_social_profiles",
                  NEW_AT_SOURCE)
STORES = "stores"
SEARCH = "search"
SITE_BESTSELLERS = "site_bestsellers"
AMAZON_PRODUCTS = "amazon_products"
META_ADS = "meta_ads"
SOCIAL_PROFILES = "social_profiles"
# What an AliExpress or Alibaba result says beyond the columns every site shares (feed v9), kept as the row's `facts`.
SUPPLIER_FACTS = ("sold_count", "discount_pct", "price_max", "min_order", "supplier_years", "supplier_level", "reorder_rate_pct",
                  "response_hours", "store_reviews", "region_views", "page_rank", "organic_rank", "sponsored_page_rank", "order_unit",
                  "supplier_country", "ship_from", "delivery", "first_available", "special_offers", "tags", "verified_supplier", "choice",
                  "free_shipping")
SUPPLIER_SITES = ("aliexpress", "alibaba")
SEARCH_BADGES = (("best_seller", "Best Seller"), ("amazon_choice", "Amazon's Choice"))  # never "Sponsored": ad_pressure.py reads that label
# Flipkart's product id (FSN) in a result's link, `pid=`: the id its category pages (connectors/flipkart.py) and its sellers use
FLIPKART_PID = re.compile(r"[?&]pid=([A-Z0-9]{16})(?:&|$)")


ONDEMAND = "ondemand"
JOB_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")


def staged_source(scraper_source: str) -> str:
    return f"scrape_{scraper_source}"


@lru_cache(maxsize=1)
def _s3():
    import boto3

    return boto3.client("s3")


def _read(key: str) -> bytes | None:
    """One feed object, or None when it isn't there (yet)."""
    if settings.scrape_feed_dir:
        path = Path(settings.scrape_feed_dir) / key
        return path.read_bytes() if path.is_file() else None
    try:
        return _s3().get_object(Bucket=settings.scrape_feed_bucket or settings.raw_archive_bucket, Key=key)["Body"].read()
    except Exception as e:  # noqa: BLE001 — NoSuchKey, or AccessDenied for a missing key without ListBucket
        if getattr(e, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404", "AccessDenied"):
            return None
        raise


def read_day(source: str, day: str) -> tuple[dict | None, list[dict], str]:
    """One source's day: read_batch of scrape/<source>/dt=<day>/."""
    return read_batch(f"{settings.scrape_feed_prefix}/{source}/dt={day}")


def read_batch(base: str) -> tuple[dict | None, list[dict], str]:
    """(manifest, records, status) of the batch under `base`: status is 'ok', 'not_complete' (no _SUCCESS yet) or 'bad_part: …'
    (sha256 mismatch)."""
    if _read(f"{base}/_SUCCESS") is None:
        return None, [], "not_complete"
    manifest = json.loads(_read(f"{base}/manifest.json"))
    records = []
    for part in manifest["parts"]:
        data = _read(part["key"]) or b""
        if hashlib.sha256(data).hexdigest() != part["sha256"]:
            return manifest, [], f"bad_part: {part['key']} does not match its sha256 (being re-published?)"
        records += [json.loads(line) for line in gzip.decompress(data).decode("utf-8").splitlines() if line]
    return manifest, records, "ok"


def market_of(rec: dict) -> str:
    """The record's market as this platform writes it (US, IN); feed records from before schema v3 are all US."""
    return (rec.get("market") or "us").upper()


def staged_row(rec: dict, manifest: dict) -> dict:
    """A feed record (post, search_term, hashtag) as a staged_raw_signals row: the scraper's documented 1:1 mapping. A post
    is one mention however many days it is seen (its id alone); a search term or hashtag is a reading per day."""
    m = rec["metrics"]
    counts = [m.get(k) for k in ("likes", "comments", "shares") if m.get(k) is not None]
    day = rec["observed_at"][:10]
    return {
        "source": staged_source(rec["source"]),
        "external_id": f"post:{rec['entity_id']}" if rec["entity_type"] == "post" else f"{rec['entity_type']}:{rec['entity_id']}:{day}",
        "raw_text": rec["title_or_snippet"],
        "engagement": sum(counts) if rec["entity_type"] == "post" and counts else None,
        "url": rec["url"],
        "published_at": datetime.fromisoformat(rec["published_at"]) if rec["published_at"] else None,
        "query": rec["query"],
        "metrics": {**m, "kind": rec["kind"], "entity_type": rec["entity_type"]},
        "collector": rec["collector"],
        "collector_run_id": f"{rec['run_id']}@{manifest['day']}#{manifest['attempt']}",
        "query_set_version": rec["watchlist_version"],
    }


def _where(sig: dict) -> str:
    q = (sig["query"] or "").split(":", 1)[-1].replace("-", " ").replace("/", ": ")
    if sig["source"] == SEARCH:  # a search signal is one site's results for one keyword; entity_id starts with the site
        return f'{sig["entity_id"].split(":", 1)[0]} search for "{sig["query"].split(":", 1)[-1]}"'
    return {"amazon_charts": f"Amazon {q}", "pinterest_trends": f"Pinterest trends {q}"}.get(sig["source"], q or sig["source"])


def signal_text(sig: dict) -> str:
    """A signal as one short factual sentence (what clustering and the Trends Explorer read). Numbers only, no verdicts."""
    t, v, last = sig["title"], sig["value"], sig["inputs"][-1]
    text = {
        "rank_climb": f"{t}: {'up' if v > 0 else 'down'} {abs(v):g} places to #{last.get('rank')} on {_where(sig)}",
        "new_on_chart": f"{t}: new at #{v:g} on {_where(sig)}",
        "price_change_pct": f"{t}: price down {abs(v):.0f}% to {last.get('price')}",
        "stock_out": f"{t}: out of stock",
        "review_velocity": f"{t}: {v:.1f} new reviews a day",
        "mention_acceleration": f"{t}: {v:.1f}x its usual weekly YouTube uploads",
        "top10_newcomers": f"{v:g} new products in the top 10 of {_where(sig)}",
    }.get(sig["metric"], f"{t}: {sig['metric']} {v:g} {sig['unit']}")
    return text[:300]


def signal_row(sig: dict, manifest: dict) -> dict:
    return {
        "source": staged_source(sig["source"]),
        "external_id": f"signal:{sig['metric']}:{sig['entity_type']}:{sig['entity_id']}:{sig['query'] or ''}:{sig['day']}",
        "raw_text": signal_text(sig),
        "engagement": None,
        "url": sig["url"],
        "published_at": None,
        "query": sig["query"],
        "metrics": {k: sig[k] for k in ("metric", "value", "unit", "window", "inputs", "entity_type", "entity_id")},
        "collector": manifest.get("collector"),
        "collector_run_id": f"signals@{manifest['day']}#{manifest['attempt']}",
        "query_set_version": None,
    }


def snapshot_row(rec: dict, rank_fallback: int) -> dict | None:
    """An Amazon chart entry as a marketplace_listing_snapshots row, or None when it can't be one (no price, an unknown chart)."""
    _, _, chart = (rec["query"] or "").partition(":")
    page_type = CHART_PAGE_TYPES.get(chart.split("/", 1)[0])
    m = rec["metrics"]
    if page_type is None or m.get("price") is None or not m.get("currency"):
        return None
    return {"marketplace": "amazon", "country": market_of(rec), "captured_on": date.fromisoformat(rec["observed_at"][:10]),
            "page_type": page_type, "query": chart, "city": "", "pincode": None, "rank": m.get("rank") or rank_fallback,
            "product_id": rec["entity_id"], "title": rec["title_or_snippet"][:300], "brand": None, "price": m["price"], "mrp": None,
            "currency": m["currency"], "rating": m.get("rating"), "rating_count": m.get("review_count"), "in_stock": None,
            "badges": [], "seller": None, "url": rec["url"], "image_url": None, "source": "scraper"}


def flipkart_fsn(url: str) -> str | None:
    """The FSN of a Flipkart product link (`pid=`), or None when the link has none."""
    match = FLIPKART_PID.search(url or "")
    return match.group(1) if match else None


def supplier_facts(rec: dict) -> dict | None:
    """The supplier facts of an AliExpress or Alibaba result that it gave a value for; None for another site or a result with none."""
    if not rec["entity_id"].startswith(SUPPLIER_SITES):
        return None
    given = {**rec["metrics"], **(rec.get("attributes") or {})}
    return {k: given[k] for k in SUPPLIER_FACTS if given.get(k) not in (None, "", [])} or None


def search_row(rec: dict) -> dict | None:
    """A `search` result (one product on one site's results for a keyword; the scraper's adapters/search.py to_record) as a
    marketplace_listing_snapshots row, or None without a price. entity_id is `<site>:<id>`; the marketplace is the site's name
    (amazon.com and amazon.in are both `amazon`, told apart by country). An id longer than the column keeps a stable hash. `mrp` is
    the scraper's `list_price` (the struck-out MRP or "was" price, from 2026-12-01), null when the result showed none. An Amazon result's
    image and its Best Seller / Amazon's Choice labels (feed v5 attributes) are kept; other sites send none. A Flipkart result is keyed
    by its FSN when its link carries one (the scraper keys it by the link's path), so it matches the seller's own id."""
    m, a = rec["metrics"], rec.get("attributes") or {}
    site, _, product_id = rec["entity_id"].partition(":")
    if site == "flipkart.com":
        product_id = flipkart_fsn(rec["url"]) or product_id
    if m.get("price") is None or not m.get("currency") or not product_id or not m.get("rank"):
        return None
    if len(product_id) > 120:
        product_id = f"{product_id[:99]}#{hashlib.sha1(product_id.encode()).hexdigest()[:20]}"
    return {"marketplace": site.split(".")[0].lower(), "country": market_of(rec), "captured_on": date.fromisoformat(rec["observed_at"][:10]),
            "page_type": "search", "query": (rec["query"] or "").partition(":")[2][:200], "city": "", "pincode": None, "rank": m["rank"],
            "product_id": product_id, "title": rec["title_or_snippet"][:300], "brand": (a.get("brand") or "")[:120] or None,
            "price": m["price"], "mrp": m.get("list_price"),
            "currency": m["currency"], "rating": m.get("rating"), "rating_count": m.get("review_count"), "in_stock": m.get("in_stock"),
            "badges": [label for key, label in SEARCH_BADGES if a.get(key)], "seller": a.get("seller"),
            "url": rec["url"], "image_url": image_link(a.get("image_url")), "source": "scraper", "facts": supplier_facts(rec)}


def site_bestseller_row(rec: dict) -> dict | None:
    """A `site_bestsellers` result (one product on a site's best-selling list for a department; the scraper's
    adapters/site_bestsellers.py, `search`'s shape with query `<market>:<department>`) as a marketplace_listing_snapshots row of
    page_type `bestseller`, or None without a price."""
    row = search_row(rec)
    return {**row, "page_type": "bestseller"} if row else None


def _amazon_asin(rec: dict) -> str | None:
    """The ASIN of a `search` record from amazon.com / amazon.in, or None for any other site or id."""
    site, _, product_id = rec["entity_id"].partition(":")
    return product_id if site.startswith("amazon.") and ASIN.fullmatch(product_id) else None


def amazon_listing_row(rec: dict) -> dict | None:
    """An organic Amazon search result (feed v5 `organic_rank`) as an amazon_listing_snapshots row, the shape of
    connectors/amazon_products.parse_listings; None for an ad-only listing, another site, or a record from before v5."""
    m, a = rec["metrics"], rec.get("attributes") or {}
    asin = _amazon_asin(rec)
    if asin is None or m.get("organic_rank") is None:
        return None
    return {"captured_on": date.fromisoformat(rec["observed_at"][:10]), "phrase": (rec["query"] or "").partition(":")[2],
            "asin": asin, "rank": m.get("page_rank"), "organic_rank": m["organic_rank"], "title": rec["title_or_snippet"][:300] or None,
            "price": m.get("price"), "rating": m.get("rating"), "reviews": m.get("review_count"),
            "bought_past_month": m.get("bought_past_month"), "best_seller": bool(a.get("best_seller")),
            "amazon_choice": bool(a.get("amazon_choice")), "special_offers": deal_labels(a.get("special_offers")),
            "image_url": image_link(a.get("image_url"))}


def amazon_related_rows(rec: dict) -> list[dict]:
    """Amazon's own related searches on a keyword (feed v11 attribute `related_searches`, on its first record) as amazon_related_searches
    rows, through connectors/amazon_products.parse_related so they read like DataForSEO's; [] for another site or a record without them."""
    related = (rec.get("attributes") or {}).get("related_searches")
    if _amazon_asin(rec) is None or not related:
        return []
    return parse_related((rec["query"] or "").partition(":")[2], date.fromisoformat(rec["observed_at"][:10]),
                         [{"type": "related_searches", "items": [{"title": t} for t in related]}])


def amazon_sponsored_row(rec: dict) -> dict | None:
    """An Amazon search result shown as an ad (feed v5 `sponsored_page_rank`) as an amazon_sponsored_snapshots row, the shape of
    connectors/amazon_products.parse_sponsored; None when it was not advertised."""
    asin, rank = _amazon_asin(rec), rec["metrics"].get("sponsored_page_rank")
    if asin is None or not isinstance(rank, int):
        return None
    return {"captured_on": date.fromisoformat(rec["observed_at"][:10]), "phrase": (rec["query"] or "").partition(":")[2],
            "asin": asin, "page_rank": rank}


def bestseller_product_row(rec: dict) -> dict | None:
    """An `amazon_products` record (the scraper's adapters/amazon_products.py) as a bestseller_product_snapshots row; None when its id is
    not an ASIN. `chart` is the chart code it was read for (`us:bestsellers/kitchen` -> `bestsellers/kitchen`)."""
    m, a = rec["metrics"], rec.get("attributes") or {}
    if not ASIN.fullmatch(rec["entity_id"]):
        return None
    return {"country": market_of(rec), "captured_on": date.fromisoformat(rec["observed_at"][:10]), "asin": rec["entity_id"],
            "chart": (rec["query"] or "").partition(":")[2][:200], "title": rec["title_or_snippet"][:300], "brand": a.get("brand"),
            "price": _money(m.get("price")), "mrp": _money(m.get("list_price")), "currency": m.get("currency"),
            "rating": Decimal(str(m["rating"])) if m.get("rating") is not None else None, "rating_count": m.get("review_count"),
            "in_stock": m.get("in_stock"), "bought_past_month": m.get("bought_past_month"), "bsr": m.get("bsr"),
            "bsr_category": a.get("bsr_category"), "sub_ranks": a.get("sub_ranks") or [], "seller": a.get("seller"),
            "first_available": a.get("first_available"), "url": rec["url"], "image_url": image_link(a.get("image_url"))}


def meta_ad_count_row(rec: dict) -> dict | None:
    """A `meta_ads` record (the scraper's adapters/meta_ads.py to_record) as a meta_ad_counts row; None without a whole, non-negative count."""
    count = rec["metrics"].get("ad_count")
    phrase = (rec["query"] or "").partition(":")[2].strip().lower()
    if not isinstance(count, int) or isinstance(count, bool) or count < 0 or not phrase:
        return None
    return {"captured_on": date.fromisoformat(rec["observed_at"][:10]), "country": market_of(rec), "phrase": phrase, "ad_count": count}


def _day(stamp: str | None) -> date | None:
    return date.fromisoformat(stamp[:10]) if stamp else None


def meta_top_ad_row(rec: dict) -> dict | None:
    """A `meta_ads` record of one ad (feed v8 `ad`) as a meta_top_ads row, without its text (migration 0104's rule); None without an
    advertiser or a phrase."""
    a, phrase = rec.get("attributes") or {}, (rec["query"] or "").partition(":")[2].strip().lower()
    if not a.get("advertiser") or not phrase:
        return None
    return {"captured_on": _day(rec["observed_at"]), "country": market_of(rec), "phrase": phrase, "ad_id": rec["entity_id"],
            "page_id": a.get("advertiser_page_id"), "page_name": a["advertiser"], "started_on": _day(rec["published_at"]),
            "platforms": a.get("platforms") or [], "ad_variants": rec["metrics"].get("ad_variants"), "landing_domain": a.get("landing_domain")}


def social_account_row(rec: dict) -> dict:
    """A `social_profiles` account (the scraper's adapters/social_profiles.py) as a social_account_snapshots row."""
    m, a = rec["metrics"], rec.get("attributes") or {}
    platform, _, handle = rec["entity_id"].partition(":")
    return {"captured_on": _day(rec["observed_at"]), "account": rec["entity_id"], "platform": a.get("platform") or platform,
            "handle": a.get("handle") or handle, "title": rec["title_or_snippet"][:300], "url": rec["url"],
            **{k: m.get(k) for k in ("followers", "following", "likes", "post_count")}, "verified": a.get("verified"),
            "category": a.get("account_category"), "bio_link": a.get("bio_link"), "image_url": image_link(a.get("image_url"))}


def social_post_row(rec: dict) -> dict:
    """One of an account's posts as a social_post_snapshots row; its `query` is the account it was read from."""
    return {"captured_on": _day(rec["observed_at"]), "post_id": rec["entity_id"], "account": rec["query"],
            "title": rec["title_or_snippet"][:300], "url": rec["url"], "views": rec["metrics"].get("views"),
            "posted_on": _day(rec["published_at"])}


def _money(value) -> Decimal | None:
    return Decimal(str(value)).quantize(Decimal("0.01")) if value is not None else None


def store_snapshot_row(rec: dict, manifest: dict) -> dict:
    """A `stores` record as a competitor_product_snapshots row (the scraper's adapters/stores.py to_record, reversed)."""
    m, a = rec["metrics"], rec.get("attributes") or {}
    return {"captured_on": date.fromisoformat(rec["observed_at"][:10]), "domain": rec["query"], "product_key": rec["entity_id"],
            "url": rec["url"], "title": rec["title_or_snippet"][:300], "brand": a.get("brand"), "product_type": a.get("product_type"),
            "tags": a.get("tags") or [], "price": _money(m.get("price")), "compare_at_price": _money(m.get("list_price")),
            "currency": m.get("currency"),
            "availability": a.get("availability") or {True: "in_stock", False: "out_of_stock"}.get(m.get("in_stock"), "unknown"),
            "rating": Decimal(str(m["rating"])) if m.get("rating") is not None else None, "reviews": m.get("review_count"),
            "image_url": a.get("image_url"), "collector_run_id": f"{rec['run_id']}@{manifest['day']}#{manifest['attempt']}"}


def new_product_signal(row: dict) -> dict:
    """A product seen at a store for the first time, as one short factual sentence ("New at allbirds.com: Tree Dasher 2, 135.00 USD")."""
    price = f", {row['price']} {row['currency'] or ''}".rstrip() if row.get("price") is not None else ""
    return {"source": NEW_AT_SOURCE, "external_id": f"{row['domain']}:{row['product_key']}",
            "raw_text": " ".join(f"New at {row['domain']}: {row['title'] or 'a product'}{price}".split())[:300],
            "engagement": None, "url": row.get("url"), "query": row["domain"], "collector": "product_scraper/stores",
            "collector_run_id": row.get("collector_run_id"),
            "metrics": {"price": str(row["price"]) if row.get("price") is not None else None,
                        "compare_at_price": str(row["compare_at_price"]) if row.get("compare_at_price") is not None else None,
                        "availability": row.get("availability")}}


async def load_store_day(manifest: dict, records: list[dict], new_at_on: bool) -> dict:
    """One day of the scraper's store reads: snapshots, "New at" signals, and each store's outcome onto its Admin -> Stores row.
    A store's outcome is applied once: only when its read is newer than the row's robots_checked_at (which it then becomes), so a
    re-read of the day, or an older day read after a newer one, changes nothing, and an admin's unblock is not undone. "New at" needs
    this read and the previous one to have seen the whole catalogue: a product missing from a sample is not new at the store."""
    from app.db import insert_raw_signals, insert_store_snapshots, known_store_products, store_targets, update_store_target

    rows: dict[str, list[dict]] = {}
    for rec in records:
        rows.setdefault(rec["query"], []).append(store_snapshot_row(rec, manifest))
    targets = await store_targets()
    out = {"domains": {}, "credits_used": 0, "stopped": None, "inserted": 0, "new_product_signals": 0}
    for t in manifest.get("targets") or []:
        s = t.get("store")
        if not s or (s.get("market") or "us").upper() != settings.market:
            continue
        domain, target = t["target"], targets.get(t["target"])
        read_at = datetime.fromisoformat(s["read_at"])
        domain_rows = rows.get(domain, [])
        known = await known_store_products(domain) if domain_rows else set()
        inserted = await insert_store_snapshots(domain_rows)
        new = 0
        fresh = target is not None and (target["robots_checked_at"] is None or read_at > target["robots_checked_at"])
        if fresh:
            if new_at_on and target["catalogue_complete"] and s["complete"]:
                new = await insert_raw_signals([new_product_signal(r) for r in domain_rows if r["product_key"] not in known and r["title"]])
            values = {"kind": s["kind"] or target["kind"], "robots_checked_at": read_at, "robots_allows": s["robots_allows"],
                      "consecutive_failures": s["consecutive_failures"], "last_error": s["last_error"],
                      "crawl_cursor": {"unfinished": True} if s["unfinished"] else None}
            if s["finished"]:
                values.update(last_crawled_at=read_at, product_count=s["product_count"], catalogue_complete=s["complete"])
            if s["blocked"] and target["blocked_at"] is None:
                values["blocked_at"] = read_at  # dropped from the published list until an admin unblocks it
            await update_store_target(target["id"], **values)
        out["domains"][domain] = {k: s.get(k) for k in ("credits", "pages", "blocks", "refused", "other_currency", "network_errors",
                                                        "llm_pages", "finished", "capped", "kind")} | {
            "products": len(domain_rows), "inserted": inserted, "new_products": new}
        out["credits_used"] += int(s.get("credits") or 0)
        out["stopped"] = out["stopped"] or s.get("stopped")
        out["inserted"] += inserted
        out["new_product_signals"] += new
    return out


def stale_sources(days: dict[str, str], enabled_sources: set[str]) -> list[str]:
    """The sources with no readable complete day in the whole window ("<source>/<day>" -> status), which the admins are alerted about
    (apps/api app/batch_alerts.py). It never finishes, or S3 refuses the read: without ListBucket the two look the same (_read).
    A source switched off in Admin -> Sources is left out. A window under 3 days says nothing: the newest days are often unfinished."""
    if settings.scrape_feed_lookback_days < 3:
        return []
    by_source: dict[str, list[str]] = {}
    for key, status in days.items():
        by_source.setdefault(key.split("/", 1)[0], []).append(status)
    return [s for s, statuses in by_source.items()
            if "ok" not in statuses and (staged_source(s) not in STAGED_SOURCES or staged_source(s) in enabled_sources)]


async def collect(today: date, enabled_sources: set[str], stores_on: bool = True) -> dict:
    """Read the last `scrape_feed_lookback_days` days of every configured feed source, oldest first, and stage what is new.
    `enabled_sources`: the staged source names an admin has on (Admin -> Sources). `stores_on`: the Admin switch `firecrawl`
    (competitor stores). summary["stores"] holds each store day's outcome by day, which Admin -> Stores reads for credits."""
    from app.db import (
        insert_amazon_related,
        insert_amazon_snapshots,
        insert_amazon_sponsored,
        insert_bestseller_products,
        insert_marketplace_listings,
        insert_meta_ad_counts,
        insert_meta_top_ads,
        insert_raw_signals,
        insert_social_accounts,
        insert_social_posts,
    )

    summary = {"days": {}, "staged": 0, "snapshots": 0, "amazon_listings": 0, "amazon_sponsored": 0, "amazon_related": 0, "bestseller_products": 0,
               "meta_ad_counts": 0, "meta_top_ads": 0, "social_accounts": 0, "social_posts": 0, "skipped_rows": 0, "other_market": 0, "stores": {}}
    for source in [s.strip() for s in settings.scrape_feed_sources.split(",") if s.strip()]:
        if source == STORES and not stores_on:
            continue
        for back in reversed(range(settings.scrape_feed_lookback_days)):
            day = (today - timedelta(days=back)).isoformat()
            manifest, records, status = await asyncio.to_thread(read_day, source, day)
            summary["days"][f"{source}/{day}"] = status
            if status != "ok":
                continue
            staged, snapshots, amazon_listings, amazon_sponsored, amazon_related = [], [], [], [], []
            if source == SOCIAL_PROFILES:  # every account, whichever market it was added to: the page is read once for both
                if staged_source(source) in enabled_sources:
                    summary["social_accounts"] += await insert_social_accounts([social_account_row(r) for r in records if r["entity_type"] == "account"])
                    summary["social_posts"] += await insert_social_posts([social_post_row(r) for r in records if r["entity_type"] == "post"])
                continue
            mine = [r for r in records if market_of(r) == settings.market]  # the other market's server reads the rest
            summary["other_market"] += len(records) - len(mine)
            if source == STORES:
                summary["stores"][day] = await load_store_day(manifest, mine, NEW_AT_SOURCE in enabled_sources)
                continue
            if source == AMAZON_PRODUCTS:
                rows = [bestseller_product_row(r) for r in mine]
                summary["skipped_rows"] += rows.count(None)
                if staged_source(source) in enabled_sources:
                    summary["bestseller_products"] += await insert_bestseller_products([r for r in rows if r])
                continue
            if source == META_ADS:
                rows = [meta_ad_count_row(r) for r in mine if r["entity_type"] != "ad"]
                ads = [meta_top_ad_row(r) for r in mine if r["entity_type"] == "ad"]
                summary["skipped_rows"] += rows.count(None) + ads.count(None)
                if staged_source(source) in enabled_sources:
                    summary["meta_top_ads"] += await insert_meta_top_ads([r for r in ads if r])
                    summary["meta_ad_counts"] += await insert_meta_ad_counts([r for r in rows if r])
                continue
            for rec in mine:
                if source == "signals":
                    staged.append(signal_row(rec, manifest))
                elif rec.get("entity_type") in ("post", "search_term", "hashtag"):
                    staged.append(staged_row(rec, manifest))
                elif rec.get("entity_type") in ("chart_entry", "product") and source in ("amazon_charts", SEARCH, SITE_BESTSELLERS):
                    row = (search_row(rec) if source == SEARCH else site_bestseller_row(rec) if source == SITE_BESTSELLERS
                           else snapshot_row(rec, rank_fallback=len(snapshots) + 1))
                    if row:
                        snapshots.append(row)
                    else:
                        summary["skipped_rows"] += 1
                    if source == SEARCH:
                        amazon_listings += [r for r in [amazon_listing_row(rec)] if r]
                        amazon_sponsored += [r for r in [amazon_sponsored_row(rec)] if r]
                        amazon_related += amazon_related_rows(rec)
            staged = [r for r in staged if r["source"] in enabled_sources]  # an admin's off-switch, per staged source
            if staged_source(source) not in enabled_sources:
                snapshots, amazon_listings, amazon_sponsored, amazon_related = [], [], [], []
            summary["staged"] += await insert_raw_signals(staged)
            summary["snapshots"] += await insert_marketplace_listings(snapshots)
            summary["amazon_listings"] += await insert_amazon_snapshots(amazon_listings)
            summary["amazon_sponsored"] += await insert_amazon_sponsored(amazon_sponsored)
            summary["amazon_related"] += await insert_amazon_related(amazon_related)
    summary["stale_sources"] = stale_sources(summary["days"], enabled_sources)
    return summary


async def load_ondemand(job_id: str) -> dict:
    """One on-demand job (product-scraper backend/ondemand.py, asked for by apps/api app/tasks/scrape_jobs.py): one phrase read now
    on the market's sites, published under scrape/ondemand/job=<id>/ as the daily `search` source's records, so it lands in the same
    tables through the same mappers. The inserts are idempotent per capture key: the next daily run of the same day adds nothing."""
    from app.db import insert_amazon_snapshots, insert_amazon_sponsored, insert_marketplace_listings

    if not JOB_ID.fullmatch(job_id):
        raise ValueError(f"not a job id: {job_id!r}")
    manifest, records, status = await asyncio.to_thread(read_batch, f"{settings.scrape_feed_prefix}/{ONDEMAND}/job={job_id}")
    if status != "ok":
        return {"status": status}
    mine = [r for r in records if market_of(r) == settings.market and r.get("entity_type") == "product"]
    snapshots = [row for row in map(search_row, mine) if row]
    return {"status": "ok", "records": len(records), "other_market": len(records) - len(mine),
            "skipped_rows": len(mine) - len(snapshots),
            "snapshots": await insert_marketplace_listings(snapshots),
            "amazon_listings": await insert_amazon_snapshots([row for row in map(amazon_listing_row, mine) if row]),
            "amazon_sponsored": await insert_amazon_sponsored([row for row in map(amazon_sponsored_row, mine) if row])}
