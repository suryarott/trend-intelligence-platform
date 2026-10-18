"""Weekly keyword dynamics (app/keyword_dynamics.py) for every phrase the API publishes in collector_seed_keywords (clients' products and
market ideas, rank order), at most `keyword_dynamics_max_phrases`. Per phrase: one Google keyword_suggestions call (100 rows) and one Amazon
related_keywords call (depth 2); then one Bing keyword_performance call per 1,000 kept keywords for the clicks.

Cost, from the 2026-10-16 probe: about $0.024 (Google) + $0.017 (Amazon) a phrase, plus $0.09 per Bing call. 43 phrases: about $1.90 a
week. A phrase read in the last REFRESH_DAYS is not paid for again, so a re-run costs nothing. Off unless KEYWORD_DYNAMICS_ENABLED and the
DataForSEO switch are on. Every raw response goes to the S3 archive and the `cost` DataForSEO reports is added up."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import MARKET, settings
from app.db import collector_seed_keywords, keyword_dynamics, session
from app.jobs import track_job
from app.keyword_dynamics import amazon_keywords, bing_clicks, google_keywords
from app.raw_archive import archive

BASE = "https://api.dataforseo.com/v3"
LOCATION_CODE, LANGUAGE_CODE = MARKET.location_code, "en"
REFRESH_DAYS = 6
BING_CHUNK = 1000
SOURCE = "dataforseo_keyword_dynamics"


async def _task(client: httpx.AsyncClient, path: str, body: dict, totals: dict) -> dict | list | None:
    """One DataForSEO call: archived, its cost counted; the task's result, or None (and an error noted) when it failed."""
    data = (await client.post(f"{BASE}/{path}", json=[body])).json()
    await archive("api", SOURCE, data, endpoint=path)
    task = (data.get("tasks") or [{}])[0]
    totals["cost_usd"] += float(task.get("cost") or 0)
    if task.get("status_code") != 20000:
        totals["errors"].append(f"{path}: {task.get('status_code')} {task.get('status_message')}")
        return None
    return task.get("result")


@track_job("keyword_dynamics_refresh")
async def run_keyword_dynamics_refresh(today: date | None = None) -> dict:
    today = today or date.today()
    totals: dict = {"phrases": 0, "keywords": 0, "cost_usd": 0.0, "errors": []}
    if not (settings.keyword_dynamics_enabled and settings.dataforseo_connector_enabled):
        return {**totals, "skipped": "keyword dynamics or the DataForSEO connector is switched off"}
    if not settings.dataforseo_login or not settings.dataforseo_password:
        return {**totals, "skipped": "DataForSEO is not configured"}
    async with session() as db:
        phrases = (await db.execute(select(collector_seed_keywords.c.keyword).order_by(collector_seed_keywords.c.rank)
                                    .limit(settings.keyword_dynamics_max_phrases))).scalars().all()
        fresh = set((await db.execute(select(keyword_dynamics.c.phrase).where(keyword_dynamics.c.captured_on >= today - timedelta(days=REFRESH_DAYS))
                                      .distinct())).scalars().all())
    todo = [p for p in phrases if p not in fresh]
    rows: list[dict] = []
    async with httpx.AsyncClient(auth=(settings.dataforseo_login, settings.dataforseo_password), timeout=120.0) as client:
        for phrase in todo:
            try:
                google = await _task(client, "dataforseo_labs/google/keyword_suggestions/live",
                                     {"keyword": phrase, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE, "limit": 100, "include_seed_keyword": True}, totals)
                amazon = await _task(client, "dataforseo_labs/amazon/related_keywords/live",
                                     {"keyword": phrase, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE, "depth": 2, "limit": 50,
                                      "include_seed_keyword": True}, totals)
            except Exception as exc:  # noqa: BLE001 — one phrase's failure must not lose the others
                totals["errors"].append(f"{phrase}: {exc}")
                continue
            totals["phrases"] += 1
            for marketplace, found in (("google", google_keywords(((google or [{}])[0] or {}).get("items") or [], phrase)),
                                       ("amazon", amazon_keywords((amazon or [{}])[0] or {}, phrase))):
                rows += [{**r, "phrase": phrase, "marketplace": marketplace, "captured_on": today} for r in found]
        clicks: dict[str, tuple[int, int]] = {}
        keywords = sorted({r["keyword"] for r in rows if len(r["keyword"]) <= 80 and len(r["keyword"].split()) <= 10})
        for i in range(0, len(keywords) if MARKET.bing else 0, BING_CHUNK):
            try:
                result = await _task(client, "keywords_data/bing/keyword_performance/live",
                                     {"keywords": keywords[i : i + BING_CHUNK], "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE,
                                      "match": "exact"}, totals)
            except Exception as exc:  # noqa: BLE001 — without clicks the keywords are still worth keeping
                totals["errors"].append(f"bing: {exc}")
                continue
            clicks.update(bing_clicks(result or []))
    for r in rows:
        r["clicks"], r["impressions"] = clicks.get(r["keyword"], (None, None))
    if rows:
        async with session() as db:
            await db.execute(pg_insert(keyword_dynamics).values(rows).on_conflict_do_nothing(constraint="uq_keyword_dynamics_capture"))
            await db.commit()
    totals["keywords"] = len(rows)
    totals["cost_usd"] = round(totals["cost_usd"], 4)  # rounded once: rounding each call drifts
    return totals


def run_keyword_dynamics_refresh_sync() -> dict:
    return asyncio.run(run_keyword_dynamics_refresh())
