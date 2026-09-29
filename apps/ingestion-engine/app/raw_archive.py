"""Raw data archive in S3 (2026-09-28). S3 is the full record of what our
API calls fetched; RDS keeps client data, derived results and a short
working copy of signals. Copied, not imported, into each service that
calls external APIs (same no-coupling reasoning as app/quota.py).

Two kinds of object, under `<kind>/<source>/dt=<UTC date>/`:
- `api`: the untouched response body of a licensed API (DataForSEO,
  YouTube, eBay, Etsy) — everything the provider returned.
- `staged`: the rows written to staging, i.e. exactly what reached RDS.
  This is the only copy for scraped sources (Apify, web scraper) and
  Slack, which keep a snippet rather than full post text by design
  (docs/DATA_ACQUISITION_TIERS.md, rules 2 and 5).

Off when RAW_ARCHIVE_BUCKET is empty (local dev, CI). On EC2 the
credentials come from the instance role (infra/terraform/s3.tf).
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import uuid
from datetime import datetime, timezone
from functools import lru_cache

from app.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _client():
    import boto3  # only needed when archiving is on

    return boto3.client("s3")


async def archive(kind: str, source: str, data, **meta) -> str | None:
    """Writes `data` (anything JSON-serializable, datetimes allowed) as one
    gzipped JSON object and returns its key, or None when archiving is
    off or failed. Never raises: the fetched data still reaches RDS."""
    if not settings.raw_archive_bucket:
        return None
    now = datetime.now(timezone.utc)
    key = f"{kind}/{source}/dt={now:%Y-%m-%d}/{now:%H%M%S}-{uuid.uuid4().hex[:8]}.json.gz"
    body = gzip.compress(
        json.dumps({"source": source, "fetched_at": now.isoformat(), **meta, "data": data}, default=str).encode()
    )
    try:
        await asyncio.to_thread(
            _client().put_object, Bucket=settings.raw_archive_bucket, Key=key, Body=body, ContentType="application/gzip"
        )
    except Exception:  # noqa: BLE001
        # ponytail: no retry spool — an S3 outage loses the archive copy of
        # that pull (RDS still gets the rows). Add a local spool if these
        # errors ever show up in the logs.
        logger.exception("raw archive failed for %s", key)
        return None
    return key
