"""Did the warnings come true? Each demand event (app/demand_sensing.py) is judged against what happened next, once enough time
has passed and the client's sales data reaches that far, so the thresholds can be tuned from results instead of opinion.

  sales_surge, search_surge,  came true when the product sold at least SURGE_HELD more over the 4 weeks from the event's week
  trend_surge                 than over the 4 weeks before the week the surge was seen in (a surge that fades at once, or a search
                              or trend signal sales never followed, did not come true)
  stockout_risk               came true when the product ran out within its lead time from the event: an out-of-stock period the
                              client entered, or a stock count of zero or less (app/stock.py)
  overstock_risk              came true when at least half the extra units it named were still unsold after the weeks it said the
                              stock should cover (sales over those weeks fell short of the stock then, less half the extra)

Pure functions on plain values (no database), tested in tests/test_warning_outcomes.py; the Scorecard reads them
(app/routers/forecasting.py). Thresholds are an [ASSUMPTION] like the others: starting values, to change from results.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import date, timedelta

WINDOW_WEEKS = 4
SURGE_HELD = 0.30  # +30% over the four weeks before
SURGE_KINDS = ("sales_surge", "search_surge", "trend_surge")
KINDS = (*SURGE_KINDS, "stockout_risk", "overstock_risk")


def _units(daily: dict[date, int], start: date, end_exclusive: date) -> int:
    return sum(u for d, u in daily.items() if start <= d < end_exclusive)


def judge(kind: str, period_start: date, details: dict, daily: dict[date, int], coverage: date | None,
          out_of_stock_days: set[date]) -> bool | None:
    """True or False once the event can be judged, None while it cannot (its window is not over in the data yet, or it lacks
    what it needs). `daily`: net units sold per day for the product; `coverage`: the last day the sales data is complete for
    (app/product_forecasts.py::sales_coverage); `out_of_stock_days`: days it was out of stock (entered periods, zero counts)."""
    if kind in SURGE_KINDS:
        after_end = period_start + timedelta(weeks=WINDOW_WEEKS)
        if coverage is None or coverage < after_end - timedelta(days=1):
            return None
        before_start = period_start - timedelta(weeks=WINDOW_WEEKS + 1)  # the 4 weeks before the week the surge was seen in
        before = _units(daily, before_start, period_start - timedelta(weeks=1))
        if before <= 0:
            return None  # nothing to compare with
        return _units(daily, period_start, after_end) >= before * (1 + SURGE_HELD)
    if kind == "stockout_risk":
        lead = details.get("lead_time_days")
        if lead is None:
            return None
        end = period_start + timedelta(days=int(lead))
        if any(period_start <= d <= end for d in out_of_stock_days):
            return True
        return None if coverage is None or coverage < end else False
    if kind == "overstock_risk":
        position, excess, need_weeks = details.get("position"), details.get("excess_units"), details.get("need_weeks")
        if position is None or excess is None or need_weeks is None:
            return None  # raised before these were recorded
        end = period_start + timedelta(days=math.ceil(float(need_weeks) * 7))
        if coverage is None or coverage < end - timedelta(days=1):
            return None
        return _units(daily, period_start, end) <= position - excess / 2
    return None


def warning_scorecard(judged: list[tuple[str, bool | None]]) -> list[dict]:
    """Per kind: how many were raised, how many can be judged yet, and how many came true."""
    by: dict[str, list[bool | None]] = defaultdict(list)
    for kind, verdict in judged:
        by[kind].append(verdict)
    out = []
    for kind in KINDS:
        verdicts = by.get(kind, [])
        decided = [v for v in verdicts if v is not None]
        true = sum(1 for v in decided if v)
        out.append({"kind": kind, "raised": len(verdicts), "judged": len(decided), "came_true": true,
                    "pct_true": round(true / len(decided), 4) if decided else None})
    return out
