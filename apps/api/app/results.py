"""What the warnings were worth to the client, month by month: the customer-facing results line ("October: 3 stockouts
avoided, $1,240 of extra stock sold down"). Built on the warning verdicts in app/warning_outcomes.py and the orders the
client marked on the Buy List (app/purchase_orders.py), and counted conservatively, so the line can be shown to a client:

  stockout avoided    a stockout_risk warning, an order for that product placed (and not cancelled) between the warning and
                      the end of its lead time, and the product did not run out in that time
  dead stock reduced  an overstock_risk warning, no new order for that product in the weeks the warning named, and at least
                      half the extra units sold in them; valued at cost from the warning's excess_value when it had a unit cost

A warning counts in the month it was raised, and only once its verdict is known (judge() is not None).

Pure functions on plain values (no database), tested in tests/test_results_logic.py; the endpoint is app/routers/results.py.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

STOCKOUT_AVOIDED = "stockout_avoided"
DEAD_STOCK_REDUCED = "dead_stock_reduced"
RESULT_KINDS = ("stockout_risk", "overstock_risk")


def warning_window_end(kind: str, period_start: date, details: dict) -> date | None:
    """The last day a warning speaks for: its lead time for stockout_risk, the weeks it named for overstock_risk. None when the
    warning lacks the field (raised before it was recorded)."""
    if kind == "stockout_risk":
        lead = details.get("lead_time_days")
        return None if lead is None else period_start + timedelta(days=int(lead))
    if kind == "overstock_risk":
        need_weeks = details.get("need_weeks")
        return None if need_weeks is None else period_start + timedelta(days=math.ceil(float(need_weeks) * 7) - 1)
    raise ValueError(f"not a results warning kind: {kind!r}")


def ordered_within(placed_on: list[date], start: date, end: date) -> bool:
    """True when any of the product's (not cancelled) orders was placed from `start` to `end`, both included."""
    return any(start <= d <= end for d in placed_on)


def classify(kind: str, verdict: bool | None, ordered: bool) -> str | None:
    """STOCKOUT_AVOIDED, DEAD_STOCK_REDUCED or None, from the warning's verdict (True: it came true) and whether the client
    ordered in its window."""
    if verdict is None:
        return None
    if kind == "stockout_risk":
        return STOCKOUT_AVOIDED if verdict is False and ordered else None
    if kind == "overstock_risk":
        return DEAD_STOCK_REDUCED if verdict is False and not ordered else None
    raise ValueError(f"not a results warning kind: {kind!r}")


def _empty_month(month: str) -> dict:
    return {
        "month": month,
        "stockout_warnings": 0, "stockout_warnings_judged": 0, "stockouts_avoided": 0, "ran_out": 0,
        "overstock_warnings": 0, "overstock_warnings_judged": 0, "dead_stock_reduced": 0,
        "dead_stock_value": None, "dead_stock_unvalued": 0,
    }


def monthly_results(rows: list[dict]) -> list[dict]:
    """Per month a warning was raised in (YYYY-MM, newest first): how many of each kind were raised and judged, stockouts
    avoided and ran out, and dead stock reduced with its value at cost (None while none had a unit cost; `dead_stock_unvalued`
    counts the reduced ones without one). Each row: kind, period_start, verdict, outcome (from classify) and excess_value."""
    months: dict[str, dict] = {}
    for r in rows:
        if r["kind"] not in RESULT_KINDS:
            raise ValueError(f"not a results warning kind: {r['kind']!r}")
        m = months.setdefault(r["period_start"].strftime("%Y-%m"), _empty_month(r["period_start"].strftime("%Y-%m")))
        judged = r["verdict"] is not None
        if r["kind"] == "stockout_risk":
            m["stockout_warnings"] += 1
            m["stockout_warnings_judged"] += judged
            m["ran_out"] += r["verdict"] is True
            m["stockouts_avoided"] += r["outcome"] == STOCKOUT_AVOIDED
            continue
        m["overstock_warnings"] += 1
        m["overstock_warnings_judged"] += judged
        if r["outcome"] != DEAD_STOCK_REDUCED:
            continue
        m["dead_stock_reduced"] += 1
        if r["excess_value"] is None:
            m["dead_stock_unvalued"] += 1
        else:
            m["dead_stock_value"] = round((m["dead_stock_value"] or 0) + float(r["excess_value"]), 2)
    return [months[k] for k in sorted(months, reverse=True)]
