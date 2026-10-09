"""Monthly seasonal outlook for every search keyword the platform already tracks (app/seasonal_outlook.py). About $0.012 a call plus
$0.00012 a keyword: roughly 3 cents for 100 keywords. Runs mid-month, when Google's previous month has usually landed; a keyword is read as of
the newest month Google reports for it, so a late month only delays the update by a month. `force` because a read made earlier this month
(by a client's upload) may predate that month's figures."""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.db import keyword_search_volume, session
from app.jobs import track_job
from app.seasonal_outlook import MAX_KEYWORDS, refresh_outlook_for


@track_job("seasonal_outlook_refresh")
async def run_seasonal_outlook_refresh() -> dict:
    async with session() as db:  # every tracked keyword: refresh_outlook_for skips the ones with too few searches itself
        keywords = (await db.execute(select(keyword_search_volume.c.keyword).order_by(keyword_search_volume.c.keyword))).scalars().all()
    total: dict = {"keywords": 0, "computed": 0, "skipped_small": 0, "errors": [], "cost_usd": 0.0, "signals": {}}
    for i in range(0, len(keywords), MAX_KEYWORDS):
        part = await refresh_outlook_for(list(keywords[i : i + MAX_KEYWORDS]), force=True)
        for k in ("keywords", "computed", "skipped_small"):
            total[k] += part[k]
        total["errors"] += part["errors"]
        total["cost_usd"] = round(total["cost_usd"] + part["cost_usd"], 4)
        for signal, n in part["signals"].items():
            total["signals"][signal] = total["signals"].get(signal, 0) + n
    return total


def run_seasonal_outlook_refresh_sync() -> dict:
    return asyncio.run(run_seasonal_outlook_refresh())
