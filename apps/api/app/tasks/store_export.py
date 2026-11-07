"""Celery task: export_store_targets — the approved competitor stores as JSON for the product scraper to read.

Approval stays here (Admin -> Stores). The product scraper (repo suryarott/product-scraper, adapters/stores.py) reads this list, reads
the stores that are due, and publishes what it found; apps/ingestion-engine app/connectors/scrape_feed.py loads that back into
competitor_product_snapshots and onto each store's row. One file per market (each server holds its own market's stores):

  {"market": "us", "generated_at": "...", "stores": [{"domain", "kind", "allow_stealth", "use_llm", "product_url_pattern",
   "locale_path", "blocked", "consecutive_failures", "catalogue_complete"}]}

`blocked`: an approved store the reads dropped (an admin unblocks it); the scraper skips it but a redirect may still reach it, as any
approved host. `consecutive_failures`: the scraper counts on from it. Written to
s3://<RAW_ARCHIVE_BUCKET>/<STORE_EXPORT_PREFIX>/dt=<day>/stores_<market>.json and .../latest_<market>.json (the one the scraper reads),
or the same paths under STORE_EXPORT_DIR locally. Daily at 02:05 UTC, before the scraper's runs.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select

from app import raw_archive
from app.config import settings
from app.db import fresh_worker_session
from app.jobs import track_job
from app.models import CollectorScrapeTarget
from app.worker import celery_app

FIELDS = ("domain", "kind", "allow_stealth", "use_llm", "product_url_pattern", "locale_path", "consecutive_failures", "catalogue_complete")


@celery_app.task(name="app.tasks.store_export.export_store_targets_task")
def export_store_targets_task() -> dict:
    return asyncio.run(export_store_targets())


async def approved_stores() -> list[dict]:
    async with fresh_worker_session() as db:
        rows = (await db.execute(select(CollectorScrapeTarget).where(CollectorScrapeTarget.status == "approved")
                                 .order_by(CollectorScrapeTarget.domain))).scalars().all()
    return [{**{f: getattr(t, f) for f in FIELDS}, "blocked": t.blocked_at is not None} for t in rows]


@track_job("export_store_targets")
async def export_store_targets() -> dict:
    if not (settings.store_export_dir or settings.raw_archive_bucket):
        return {"skipped_disabled": True, "reason": "no RAW_ARCHIVE_BUCKET or STORE_EXPORT_DIR"}
    now = datetime.now(timezone.utc)
    stores = await approved_stores()
    market = settings.market.lower()
    body = json.dumps({"market": market, "generated_at": now.isoformat(timespec="seconds"), "stores": stores}, indent=1).encode()
    prefix = settings.store_export_prefix.strip("/")
    keys = [f"{prefix}/dt={now:%Y-%m-%d}/stores_{market}.json", f"{prefix}/latest_{market}.json"]
    for key in keys:  # the dated copy first: a failure leaves yesterday's latest in place, never a half-written one
        if settings.store_export_dir:
            path = Path(settings.store_export_dir) / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        else:
            await asyncio.to_thread(raw_archive._client().put_object, Bucket=settings.raw_archive_bucket, Key=key, Body=body,
                                    ContentType="application/json")
    return {"stores": len(stores), "blocked": sum(s["blocked"] for s in stores), "written": keys}
