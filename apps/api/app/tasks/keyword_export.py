"""Celery task: export_keywords — the day's search phrases as one CSV for the product scraper to pick up.

The platform knows nothing about scraping: it only publishes what is worth searching, and later reads what the scraper wrote
back (apps/ingestion-engine app/connectors/scrape_feed.py). The file, one per market, in order:

  client    what the clients sell (collector_seed_keywords, own products first, then market ideas; app/tasks/client_keywords.py)
  rank      the phrases clients track in the rank tracker beyond their products' own (collector_rank_phrases, same task)
  rising    search phrases whose weekly Google Trends reading is rising (keyword_market_trends, read in the last 14 days)
  trend     the names of live trends: not merged or retired, seen in the last 7 days, not declining or dormant
  chart     phrases of products on the Best Sellers charts in the last 7 days (market_product_phrases)

Each phrase once, in lower case (the first reason wins), at most KEYWORD_EXPORT_LIMIT rows. Columns `kind,value,market,origin,rank`: the
scraper's Watchlist CSV import reads kind/value/market and ignores the rest. Written to
s3://<RAW_ARCHIVE_BUCKET>/<KEYWORD_EXPORT_PREFIX>/dt=<day>/keywords_<market>.csv and .../latest_<market>.csv (the one the
scraper reads), or the same paths under KEYWORD_EXPORT_DIR locally. Daily at 02:00 UTC, before the scraper's 03:00 run.
"""

from __future__ import annotations

import asyncio
import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app import raw_archive
from app.config import settings
from app.db import fresh_worker_session
from app.jobs import track_job
from app.models import CollectorRankPhrase, CollectorSeedKeyword, KeywordMarketTrend, MarketProductPhrase, Trend
from app.worker import celery_app

LIVE_STAGES = ("EMERGING", "ACCELERATING")  # plus no stage yet: a new trend has too little history for one
# A trend's title is not always a search phrase: "Hiking Gear Demand" is searched as "hiking gear", and a title that is a whole
# sentence (the AI naming failed, so the raw post text was kept) is skipped. ponytail: a fixed word list; widen it if other
# filler words show up in the titles.
TITLE_FILLER = {"demand", "surge", "interest", "trend", "trends", "boom", "craze"}
MAX_WORDS = 6


def search_phrase(text: str | None, origin: str) -> str | None:
    words = (text or "").lower().split()
    if origin == "trend":
        if words and words[-1] in TITLE_FILLER:
            words = words[:-1]
        if len(words) > MAX_WORDS:
            return None
    return " ".join(words) or None


@celery_app.task(name="app.tasks.keyword_export.export_keywords_task")
def export_keywords_task() -> dict:
    return asyncio.run(export_keywords())


async def compile_keywords(now: datetime) -> list[tuple[str, str]]:
    """(phrase, origin) pairs, each phrase once, at most settings.keyword_export_limit."""
    async with fresh_worker_session() as db:
        groups = {
            "client": (await db.execute(select(CollectorSeedKeyword.keyword).order_by(CollectorSeedKeyword.rank))).scalars().all(),
            "rank": (await db.execute(select(CollectorRankPhrase.phrase).order_by(CollectorRankPhrase.rank))).scalars().all(),
            "rising": (await db.execute(
                select(KeywordMarketTrend.keyword)
                .where(KeywordMarketTrend.status == "ok", KeywordMarketTrend.direction == "rising",
                       KeywordMarketTrend.fetched_at >= now - timedelta(days=14))
                .order_by(KeywordMarketTrend.score.desc()))).scalars().all(),
            "trend": (await db.execute(
                select(Trend.name)
                .where(Trend.status != "merged", Trend.updated_at >= now - timedelta(days=7),
                       Trend.lifecycle_stage.is_(None) | Trend.lifecycle_stage.in_(LIVE_STAGES))
                .order_by(Trend.total_engagement.desc()))).scalars().all(),
            "chart": (await db.execute(
                select(MarketProductPhrase.phrase)
                .where(MarketProductPhrase.last_seen_on >= (now - timedelta(days=7)).date())
                .order_by(MarketProductPhrase.last_seen_on.desc()))).scalars().all(),
        }
    seen: dict[str, str] = {}
    for origin, texts in groups.items():
        for text in texts:
            phrase = search_phrase(text, origin)
            if phrase:
                seen.setdefault(phrase, origin)
    return list(seen.items())[: settings.keyword_export_limit]


def to_csv(rows: list[tuple[str, str]], market: str) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["kind", "value", "market", "origin", "rank"])
    writer.writerows(["keyword", phrase, market, origin, rank] for rank, (phrase, origin) in enumerate(rows, start=1))
    return out.getvalue()


@track_job("export_keywords")
async def export_keywords() -> dict:
    if not (settings.keyword_export_dir or settings.raw_archive_bucket):
        return {"skipped_disabled": True, "reason": "no RAW_ARCHIVE_BUCKET or KEYWORD_EXPORT_DIR"}
    now = datetime.now(timezone.utc)
    rows = await compile_keywords(now)
    market = settings.market.lower()
    body = to_csv(rows, market).encode()
    prefix = settings.keyword_export_prefix.strip("/")
    keys = [f"{prefix}/dt={now:%Y-%m-%d}/keywords_{market}.csv", f"{prefix}/latest_{market}.csv"]
    for key in keys:  # the dated copy first: a failure leaves yesterday's latest in place, never a half-written one
        if settings.keyword_export_dir:
            path = Path(settings.keyword_export_dir) / key
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
        else:
            await asyncio.to_thread(raw_archive._client().put_object, Bucket=settings.raw_archive_bucket, Key=key, Body=body,
                                    ContentType="text/csv; charset=utf-8")
    origins = {o: sum(1 for _, x in rows if x == o) for o in ("client", "rising", "trend", "chart")}
    return {"keywords": len(rows), **origins, "written": keys}
