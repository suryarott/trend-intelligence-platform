"""The seasonal outlook per search keyword: "in each of the last two years this stretch of the year rose (or fell) by at least X%".

docs/SEARCH_DEMAND_MODEL_REPORT.md has the evidence behind the thresholds (app/search_growth.py::seasonal_outlook). This module fetches the
monthly history for keywords that have none fresh, reads each with that function, and saves only the derived numbers to
keyword_seasonal_outlook (never the monthly series). Used by the monthly job (app/jobs/seasonal_outlook_refresh.py) and, for a client's
new products, by app/keyword_cache.py::refresh_search_volume_for, so an upload shows its outlook in the same analysis run.

It shows a pattern; it does not feed the demand signal or the buy list.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.connectors.dataforseo_history import DataForSeoHistoryConnector
from app.db import keyword_search_volume, keyword_seasonal_outlook, session
from app.search_growth import MIN_SEARCHES, seasonal_outlook

OUTLOOK_TTL = timedelta(days=25)  # the history gains one month a month; a read from the last 25 days is current enough
MAX_KEYWORDS = 1400  # two history calls (about $0.30 at the very most) for one request


def tidy(keywords: list[str]) -> list[str]:
    return sorted({" ".join(str(k).lower().split()) for k in keywords if k})[:MAX_KEYWORDS]


def dec(value: float | None) -> Decimal | None:
    """1279.7 as the decimal 1279.7, not the float's 1279.70000000000004547..."""
    return None if value is None else Decimal(str(value))


def as_first_of_month(month_number: int | None) -> date | None:
    return None if month_number is None else date(month_number // 12, month_number % 12 + 1, 1)


async def refresh_outlook_for(keywords: list[str], force: bool = False) -> dict:
    """Outlook for these keywords, now. Only keywords the search-volume cache says have MIN_SEARCHES or more are looked up (nothing to read
    under that); a keyword with a read from the last 25 days is not paid for again unless `force`. Returns what was done and what it cost."""
    unique = tidy(keywords)
    out: dict = {"keywords": len(unique), "computed": 0, "already_fresh": 0, "skipped_small": 0, "errors": [], "cost_usd": 0.0, "signals": {}}
    if not unique:
        return out
    async with session() as db:
        volumes = dict((await db.execute(select(keyword_search_volume.c.keyword, keyword_search_volume.c.search_volume).where(keyword_search_volume.c.keyword.in_(unique)))).all())
        computed = dict((await db.execute(select(keyword_seasonal_outlook.c.keyword, keyword_seasonal_outlook.c.computed_at).where(keyword_seasonal_outlook.c.keyword.in_(unique)))).all())
    now = datetime.now(timezone.utc)
    big = [k for k in unique if (volumes.get(k) or 0) >= MIN_SEARCHES]
    out["skipped_small"] = len(unique) - len(big)
    todo = [k for k in big if force or k not in computed or computed[k] < now - OUTLOOK_TTL]
    out["already_fresh"] = len(big) - len(todo)
    if not todo:
        return out
    try:
        connector = DataForSeoHistoryConnector()
    except RuntimeError as exc:
        out["errors"].append(str(exc))
        return out
    records, errors = await connector.fetch(todo)
    out["errors"], out["cost_usd"] = errors, round(connector.cost_usd, 4)
    newest = max((m for r in records for m, _ in r["months"]), default=None)  # the newest month Google has reported, for the whole batch
    rows = []
    for r in records:
        read = seasonal_outlook(r["months"], newest) if r["months"] else {"signal": "insufficient", "as_of": newest, "searches_3m": None, "last_year_pct": None,
                                                                          "two_years_ago_pct": None, "months_of_history": 0, "note": "no figures from Google"}
        rows.append({"keyword": r["keyword"], "signal": read["signal"], "as_of": as_first_of_month(read["as_of"]), "searches_3m": read["searches_3m"],
                     "last_year_pct": dec(read["last_year_pct"]), "two_years_ago_pct": dec(read["two_years_ago_pct"]), "months_of_history": read["months_of_history"],
                     "note": read["note"]})
        out["signals"][read["signal"]] = out["signals"].get(read["signal"], 0) + 1
    if rows:
        async with session() as db:
            stmt = pg_insert(keyword_seasonal_outlook).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=["keyword"],
                set_={c: stmt.excluded[c] for c in ("signal", "as_of", "searches_3m", "last_year_pct", "two_years_ago_pct", "months_of_history", "note")}
                | {"computed_at": datetime.now(timezone.utc)},
            )
            await db.execute(stmt)
            await db.commit()
    out["computed"] = len(rows)
    return out
