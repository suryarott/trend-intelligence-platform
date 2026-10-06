"""Spotting probable stockouts in a product's sales, so the client can confirm them in one click instead of remembering
dates. A stockout looks like a stretch of days with no sales in a product that normally sells every day, after which
sales come back. Entered stockouts (app/models.py::ProductStockout) are put back to the product's normal rate by the
forecast (app/demand_forecast.py); a suggestion changes nothing until the client confirms it.

Pure maths on daily rows (no database), tested in tests/test_stockout_detect.py.

Why these thresholds ([ASSUMPTION], starting values to confirm on real pilot data): a product that sells about one a day
or more has a 7-day gap by chance about once in a thousand starts (e^-7), so a gap that long in a product that busy is
far more likely a supply problem than a quiet spell. A slower product is not suggested at all, because its gaps are
normal. Sales must return afterwards: a product that simply stopped selling is not a stockout.
"""

from __future__ import annotations

from datetime import date, timedelta

MIN_RUN_DAYS = 7  # no sales for at least this many days in a row
MAX_RUN_DAYS = 90  # longer than this is more likely a discontinued or seasonal product than a stockout
MIN_DAILY_RATE = 1.0  # units a day in the 4 weeks before; slower products have gaps all the time
LOOKBACK_DAYS = 28
RESUME_DAYS = 7  # sales are looked at for at least this long afterwards
RESUME_SHARE = 0.5  # and must have come back to at least half the earlier rate
MIN_HISTORY_DAYS = LOOKBACK_DAYS + MIN_RUN_DAYS + RESUME_DAYS
MAX_SUGGESTIONS = 10


def _overlaps(start: date, end: date, periods: list[tuple[date, date | None]], today: date) -> bool:
    return any(start <= (p_end or today) and p_start <= end for p_start, p_end in periods)


def suggest_stockouts(
    rows: list[dict],
    stockouts: list[tuple[date, date | None]],
    dismissed: list[tuple[date, date]],
    today: date,
) -> list[dict]:
    """Probable stockouts in daily sales rows ({sale_date, units_sold, returned_units}), newest first, leaving out any
    stretch that overlaps one the client already entered or already said was not a stockout."""
    if not rows:
        return []
    by_day: dict[date, int] = {}
    for r in rows:
        by_day[r["sale_date"]] = by_day.get(r["sale_date"], 0) + int(r["units_sold"] or 0) - int(r.get("returned_units") or 0)
    first, last = min(by_day), max(by_day)
    if (last - first).days + 1 < MIN_HISTORY_DAYS:
        return []

    def units(day: date) -> int:
        return max(0, by_day.get(day, 0))

    out: list[dict] = []
    day = first + timedelta(days=LOOKBACK_DAYS)
    while day <= last:
        if units(day) > 0:
            day += timedelta(days=1)
            continue
        start = day
        while day <= last and units(day) == 0:
            day += timedelta(days=1)
        end = day - timedelta(days=1)  # the last empty day of the run
        length = (end - start).days + 1
        if not MIN_RUN_DAYS <= length <= MAX_RUN_DAYS:
            continue
        before = sum(units(start - timedelta(days=i)) for i in range(1, LOOKBACK_DAYS + 1)) / LOOKBACK_DAYS
        if before < MIN_DAILY_RATE:
            continue
        after_days = min(14, (last - end).days)
        if after_days < RESUME_DAYS:  # the data stops too soon after to tell a stockout from a file that ends
            continue
        after = sum(units(end + timedelta(days=i)) for i in range(1, after_days + 1)) / after_days
        if after < RESUME_SHARE * before:
            continue
        if _overlaps(start, end, stockouts, today) or _overlaps(start, end, [(s, e) for s, e in dismissed], today):
            continue
        normal = round(before * 7)
        out.append({
            "start_date": start.isoformat(), "end_date": end.isoformat(), "days": length, "normal_per_week": normal,
            "reason": f"No sales for {length} days in a product that normally sells about {normal} a week, and sales came back after.",
        })
    out.sort(key=lambda s: s["start_date"], reverse=True)
    return out[:MAX_SUGGESTIONS]
