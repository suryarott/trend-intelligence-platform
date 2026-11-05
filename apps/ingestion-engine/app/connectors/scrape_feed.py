"""The product scraper's daily feed (repo suryarott/product-scraper, docs/FEED_SCHEMA.md there): days it has published to
s3://<bucket>/scrape/<source>/dt=<day>/ as part-0000.jsonl.gz + manifest.json, then _SUCCESS when the day is complete.

A day is read only after its _SUCCESS, and a part only when its sha256 matches the manifest. Where each row lands (owner
decision 2026-11-02, the scraper's UPSCALE_PLAN.md D4):

  posts, search terms (YouTube, Pinterest)  -> staged_raw_signals -> raw_signals (trend clustering)
  the daily signals file (price drops, rank climbs, new on chart, ...) -> staged_raw_signals, one short sentence each
  Amazon chart entries                      -> marketplace_listing_snapshots (page_type new_arrivals / bestseller)
  product-crawl rows                        -> not read: they stay in S3 (that table needs a rank, the crawl has none)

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
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

CHART_PAGE_TYPES = {"new-releases": "new_arrivals", "bestsellers": "bestseller"}  # Movers & Shakers is blocked: never published
# The scraper's sources whose rows can reach the platform, as Admin -> Sources names (apps/api app/ingestion/sources.py).
STAGED_SOURCES = ("scrape_generic_product", "scrape_amazon_charts", "scrape_youtube_search", "scrape_pinterest_trends")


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
    """(manifest, records, status): status is 'ok', 'not_complete' (no _SUCCESS yet) or 'bad_part: …' (sha256 mismatch)."""
    base = f"{settings.scrape_feed_prefix}/{source}/dt={day}"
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


async def collect(today: date, enabled_sources: set[str]) -> dict:
    """Read the last `scrape_feed_lookback_days` days of every configured feed source and stage what is new.
    `enabled_sources`: the staged source names an admin has on (Admin -> Sources)."""
    from app.db import insert_marketplace_listings, insert_raw_signals

    summary = {"days": {}, "staged": 0, "snapshots": 0, "skipped_rows": 0, "other_market": 0}
    for source in [s.strip() for s in settings.scrape_feed_sources.split(",") if s.strip()]:
        for back in range(settings.scrape_feed_lookback_days):
            day = (today - timedelta(days=back)).isoformat()
            manifest, records, status = await asyncio.to_thread(read_day, source, day)
            summary["days"][f"{source}/{day}"] = status
            if status != "ok":
                continue
            staged, snapshots = [], []
            mine = [r for r in records if market_of(r) == settings.market]  # the other market's server reads the rest
            summary["other_market"] += len(records) - len(mine)
            for rec in mine:
                if source == "signals":
                    staged.append(signal_row(rec, manifest))
                elif rec.get("entity_type") in ("post", "search_term", "hashtag"):
                    staged.append(staged_row(rec, manifest))
                elif rec.get("entity_type") == "chart_entry":
                    row = snapshot_row(rec, rank_fallback=len(snapshots) + 1)
                    if row:
                        snapshots.append(row)
                    else:
                        summary["skipped_rows"] += 1
            staged = [r for r in staged if r["source"] in enabled_sources]  # an admin's off-switch, per staged source
            if staged_source(source) not in enabled_sources:
                snapshots = []
            summary["staged"] += await insert_raw_signals(staged)
            summary["snapshots"] += await insert_marketplace_listings(snapshots)
    return summary
