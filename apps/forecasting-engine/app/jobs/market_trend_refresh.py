"""Google Trends refresh for every client's product keywords, so every product page
has its curve.

Runs every 6 hours but only fetches keywords with no fresh reading, so it costs
nothing on most runs: a product added today gets its curve within hours, and each
keyword is re-read about once a week.

For each organisation: its own active products first, then its industry market
ideas (status 'watchlist', apps/api/app/market_watchlist.py), at most
settings.market_trend_products_per_org distinct keywords. Their search keywords are
pooled across organisations and de-duplicated (a keyword's curve is not any client's
data, so two clients selling "creatine powder" cost one call), the ones without a
fresh reading are fetched (app/connectors/google_trends.py), turned into a score
(app/market_trend.py) and stored in keyword_market_trends, which apps/api reads.

A phrase Google has too little data on is read through its closest broader search when
there is one (status "broader", metrics.read_as says which); only if that has no data
either is it "no_data".

A failed fetch leaves any earlier good reading in place (it simply ages out
in the API after a few weeks) and is retried on the next run; a first-ever failure
is recorded so the job does not hammer the same keyword within a day.

Read-only against `products` (app_forecasting has SELECT only, RLS-scoped: the
same set_tenant()-per-org loop as product_keyword_refresh.py).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.config import settings
from app.connectors.google_trends import fetch_weekly_interest
from app.db import active_organizations, keyword_market_trends, organizations, products, session, set_tenant
from app.jobs import track_job
from app.market_trend import compute_market_trend
from app.product_keywords import keyword_for_product

# Just under a week, not exactly 7 days: a reading is stamped minutes after its run starts, so at
# an exact 7 days the next week's run still saw it as fresh and skipped it (a refresh every 8 days
# or, on a weekly schedule, every second week).
CACHE_TTL = timedelta(days=6, hours=12)
FAILED_RETRY = timedelta(days=1)
SERIES_KEPT = 260  # weeks (five years)


_CONNECTORS = {"and", "or", "with", "for", "of", "in", "&", "+"}


def _broader(keyword: str) -> list[str]:
    """The closest broader searches for a phrase Google has too little data on: the same
    phrase without its leading words, down to two words ("kashmir willow cricket bat" ->
    "willow cricket bat", "cricket bat"). English noun phrases end in what the thing is, so
    dropping from the front keeps it. A phrase naming two things ("sleeping bag and pad") gets
    none: its tail is not a smaller version of it. ponytail: word-dropping, no NLP; it can pick
    an odd tail ("running vest hydration" -> "vest hydration"), which is why the card says what
    was actually read. At most two extra calls per keyword."""
    words = keyword.split()
    if _CONNECTORS & set(words):
        return []
    return [" ".join(words[i:]) for i in range(1, len(words) - 1)]


async def _wanted_keywords() -> list[str]:
    """Keywords to have a reading for; own products' keywords before market ideas'.

    The per-organisation cap counts DISTINCT keywords, not products: many SKUs share one
    generic phrase ("dog bed"), so capping product rows would leave the later SKUs of a
    big catalogue without a curve even though their keyword costs nothing extra."""
    rank: dict[str, int] = {}
    async with session() as db:
        org_ids = (await db.execute(active_organizations())).scalars().all()
    for org_id in org_ids:
        async with session() as db:
            await set_tenant(db, org_id)
            rows = (
                await db.execute(
                    select(products.c.name, products.c.attributes, products.c.status)
                    .where(products.c.status.in_(("active", "watchlist")))
                    .order_by(products.c.status != "active", products.c.created_at)
                )
            ).all()
        kept: set[str] = set()
        for name, attributes, status in rows:
            keyword = keyword_for_product(name, attributes)
            if not keyword or (keyword not in kept and len(kept) >= settings.market_trend_products_per_org):
                continue
            kept.add(keyword)
            rank[keyword] = min(rank.get(keyword, 1), 0 if status == "active" else 1)
    return sorted(rank, key=rank.__getitem__)  # stable: own products first


async def _needs_reading(keywords: list[str]) -> list[str]:
    async with session() as db:
        rows = (
            await db.execute(
                select(keyword_market_trends.c.keyword, keyword_market_trends.c.status, keyword_market_trends.c.fetched_at)
                .where(keyword_market_trends.c.keyword.in_(keywords))
            )
        ).all()
    now = datetime.now(timezone.utc)
    fresh = {
        keyword for keyword, status, fetched_at in rows
        if fetched_at >= now - (FAILED_RETRY if status == "failed" else CACHE_TTL)
    }
    return [k for k in keywords if k not in fresh]


async def _save_reading(keyword: str, status: str, **values) -> None:
    row = {"keyword": keyword, "status": status, "fetched_at": datetime.now(timezone.utc), **values}
    stmt = pg_insert(keyword_market_trends).values(**row)
    async with session() as db:
        await db.execute(stmt.on_conflict_do_update(index_elements=["keyword"], set_={k: stmt.excluded[k] for k in row if k != "keyword"}))
        await db.commit()


async def _save_failure(keyword: str, error: str) -> None:
    stmt = pg_insert(keyword_market_trends).values(
        keyword=keyword, status="failed", error=error[:500], fetched_at=datetime.now(timezone.utc)
    )
    async with session() as db:
        # A keyword that already has a reading keeps it: the failure is only retried.
        await db.execute(stmt.on_conflict_do_nothing(index_elements=["keyword"]))
        await db.commit()


async def _refresh(todo: list[str], max_cost_usd: float | None = None) -> dict:
    """Reads Google Trends for each keyword in `todo` and saves the result. With max_cost_usd, stops starting new
    keywords once that much is spent (they are reported as `skipped_budget`)."""
    counts = {"ok": 0, "broader": 0, "no_data": 0, "failed": 0}
    cost = 0.0
    skipped_budget = 0
    for keyword in todo:
        if max_cost_usd is not None and cost >= max_cost_usd:
            skipped_budget += 1
            continue
        spent = 0.0
        read_as = None
        try:
            series, source, call_cost = await fetch_weekly_interest(keyword)
            spent += call_cost
            result = compute_market_trend(series)
            if result is None:  # too little data for the exact phrase: try the closest broader searches
                for broader in _broader(keyword):
                    series, source, call_cost = await fetch_weekly_interest(broader)
                    spent += call_cost
                    result = compute_market_trend(series)
                    if result is not None:
                        read_as = broader
                        break
        except Exception as exc:  # noqa: BLE001 — one keyword's failure must not stop the rest
            cost += spent
            await _save_failure(keyword, str(exc))
            counts["failed"] += 1
            continue
        cost += spent
        if result is None:
            await _save_reading(
                keyword, "no_data", source=source, cost_usd=spent,
                error="Too little Google search interest to read a trend.",
                score=None, direction=None, metrics=None, series=None,
            )
            counts["no_data"] += 1
            continue
        # status "broader" is not "ok" on purpose: apps/api scores only "ok" readings, so a curve
        # for a different, wider search never moves this product's opportunity score or restock size.
        status = "broader" if read_as else "ok"
        await _save_reading(
            keyword, status, source=source, cost_usd=spent, error=None, score=result["score"],
            direction=result["direction"], metrics={**result["metrics"], "read_as": read_as} if read_as else result["metrics"],
            series=[[d.isoformat(), v] for d, v in series[-SERIES_KEPT:]],
        )
        counts[status] += 1
    return {"fetched": len(todo) - skipped_budget, "skipped_budget": skipped_budget, **counts, "cost_usd": round(cost, 4)}


@track_job("market_trend_refresh")
async def run_market_trend_refresh() -> dict:
    wanted = await _wanted_keywords()
    todo = (await _needs_reading(wanted))[: settings.market_trend_max_keywords_per_run] if wanted else []
    summary = await _refresh(todo)
    return {"keywords_wanted": len(wanted), "already_fresh": len(wanted) - len(todo) if wanted else 0, **summary}


@track_job("market_trend_refresh_for_keywords")
async def refresh_market_trends_for(keywords: list[str], max_cost_usd: float = 0.5) -> dict:
    """A reading for just these keywords (a client's new products), now: apps/api calls this when products are
    uploaded. The per-organisation and per-run caps of the scheduled job do not apply (the budget is the limit);
    a keyword with a fresh reading is left alone."""
    clean = list(dict.fromkeys(" ".join(str(k).lower().split()) for k in keywords if k))[:60]
    todo = await _needs_reading(clean) if clean else []
    summary = await _refresh(todo, max_cost_usd)
    return {"keywords": len(clean), "already_fresh": len(clean) - len(todo), **summary}


def refresh_market_trends_for_sync(keywords: list[str], max_cost_usd: float = 0.5) -> dict:
    return asyncio.run(refresh_market_trends_for(keywords, max_cost_usd))


def run_market_trend_refresh_sync() -> dict:
    return asyncio.run(run_market_trend_refresh())
