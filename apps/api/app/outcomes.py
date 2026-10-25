"""Scoring what we said against what happened: the foundation for knowing whether recommendations and forecasts
are any good, and for improving them from real outcomes.

Two things are recorded and later scored, each written once and never revised (so the history cannot be quietly
rewritten by a later upload or a changed rule):
  - every weekly unit forecast: scored week by week once the week is over (forecast_week_outcomes);
  - every weekly restock recommendation: scored once the days the order had to cover are over
    (purchase_recommendation_outcomes).

Pure functions on plain values (no database), tested in tests/test_outcomes_logic.py. The jobs that read and write the
rows are in app/tasks/outcomes.py; the screen is the "Scorecard" part of the Forecast accuracy tab.

Every threshold here is an [ASSUMPTION] in the sense the rest of this codebase uses: a starting value that the first
pilot outcomes should confirm or change, kept in one place.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timezone

from app.stock import STALE_AFTER_DAYS

# A recommendation is "right-sized" when it is within this share of what turned out to be needed.
RIGHT_SIZE_TOLERANCE = 0.20
# An 80% range (10th to 90th percentile) should hold the actual week about 80% of the time.
RANGE_TARGET = 0.80
# Sales for the last days of a window can land late (a CSV uploaded the next morning, a 6-hourly Shopify sync), and a
# score is written once, so a window is scored only after this many full days have passed after it ends.
SETTLE_DAYS = 2

VERDICTS = ("right_sized", "too_little", "too_much", "unclear")


def needed_units(sold: int, safety_stock: int, stock_at_decision: int, on_order: int = 0) -> int:
    """What an order had to be: what sold over the days it covered, plus the safety stock, less what was on hand and what
    was already on the way (open purchase orders, migration 0086)."""
    return max(0, sold + safety_stock - stock_at_decision - on_order)


def recommendation_verdict(qty: int, needed: int, moq: int = 1, stockout_days: int = 0) -> str:
    """Was the recommended quantity about right?
    too_little   it was clearly short of what was needed (true even if the product also ran out: the need is at least that)
    unclear      the product ran out during the period, so what sold understates the need and 'right' or 'too much'
                 cannot be told
    too_much     it was above the need by more than the tolerance and more than one minimum order quantity
                 (the quantity is rounded up to the MOQ, so a miss smaller than that is expected)
    right_sized  otherwise"""
    tolerance = RIGHT_SIZE_TOLERANCE * needed
    if qty < needed - tolerance:
        return "too_little"
    if stockout_days > 0:
        return "unclear"
    if qty > needed + max(tolerance, max(moq, 1)):
        return "too_much"
    return "right_sized"


def judged_decisions(rows: list[dict]) -> tuple[list[dict], dict]:
    """The scored recommendations that count as separate decisions on a known stock figure, and how many were set aside:
      stale_stock  made on a stock count more than STALE_AFTER_DAYS old (app/stock.py): what was "needed" rests on a
                   number that was already wrong, so the verdict says nothing about the recommendation. Rows from before
                   counts were dated (no stock_as_of) are kept.
      repeat       the same product's advice again while the days an earlier counted one covered were not over. Each
                   Monday re-states the advice, and the client places one order, not twelve; pooling every Monday would
                   count one decision a dozen times and let a single product carry the record. The first counted one of
                   each run stands; rows whose product was deleted (no product_id) cannot be told apart and are kept.
    Rows without these fields (callers that do not pass them) are all kept."""
    fresh, stale = [], 0
    for r in rows:
        as_of = r.get("stock_as_of")
        if as_of is not None and (r["window_start"] - as_of.astimezone(timezone.utc).date()).days > STALE_AFTER_DAYS:
            stale += 1
        else:
            fresh.append(r)
    kept: list[dict] = []
    repeats, covered_until = 0, {}
    for r in sorted(fresh, key=lambda r: (str(r.get("product_id")), r.get("window_start"))):
        product, end = r.get("product_id"), r.get("window_end")
        if product is not None and end is not None and product in covered_until and r["window_start"] < covered_until[product]:
            repeats += 1
            continue
        if product is not None and end is not None:
            covered_until[product] = end
        kept.append(r)
    return kept, {"repeats": repeats, "stale_stock": stale}


def score_forecast_week(forecast: float, low: float, high: float, naive: float | None, actual: float) -> dict:
    return {
        "abs_error": round(abs(forecast - actual), 2),
        "naive_abs_error": None if naive is None else round(abs(naive - actual), 2),
        "in_range": bool(low <= actual <= high),
    }


def _share(numerator: float, denominator: float, digits: int = 4) -> float | None:
    return round(numerator / denominator, digits) if denominator > 0 else None


def forecast_scorecard(rows: list[dict]) -> dict:
    """Pools scored forecast weeks (each: product_id, week_start, weeks_ahead, method, forecast, actual, abs_error,
    naive_abs_error, in_range). Pooled by units, so a big seller's miss counts for more than a slow one's."""
    actual_total = sum(r["actual"] for r in rows)
    abs_total = sum(r["abs_error"] for r in rows)
    with_naive = [r for r in rows if r["naive_abs_error"] is not None]
    naive_actual = sum(r["actual"] for r in with_naive)
    wmape = _share(abs_total, actual_total)
    naive_wmape = _share(sum(r["naive_abs_error"] for r in with_naive), naive_actual)
    improvement = 0
    if wmape is not None and naive_wmape:
        improvement = max(0, round((naive_wmape - wmape) / naive_wmape * 100))

    def group(key_fn, label):
        buckets: dict = defaultdict(list)
        for r in rows:
            buckets[key_fn(r)].append(r)
        out = []
        for key in sorted(buckets):
            part = buckets[key]
            part_actual = sum(r["actual"] for r in part)
            naive_part = [r for r in part if r["naive_abs_error"] is not None]
            out.append({
                label: key, "scored": len(part), "wmape": _share(sum(r["abs_error"] for r in part), part_actual),
                "naive_wmape": _share(sum(r["naive_abs_error"] for r in naive_part), sum(r["actual"] for r in naive_part)),
                "range_coverage": _share(sum(1 for r in part if r["in_range"]), len(part)),
            })
        return out

    return {
        "scored_weeks": len(rows),
        "products": len({r["product_id"] for r in rows}),
        "wmape": wmape,
        "naive_wmape": naive_wmape,
        "improvement_pct": improvement,
        "bias_pct": None if actual_total <= 0 else round(sum(r["forecast"] - r["actual"] for r in rows) / actual_total * 100, 1),
        "range_coverage": _share(sum(1 for r in rows if r["in_range"]), len(rows)),
        "range_target": RANGE_TARGET,
        "by_weeks_ahead": group(lambda r: r["weeks_ahead"], "weeks_ahead"),
        "by_method": group(lambda r: r["method"], "method"),
        "over_time": group(lambda r: r["week_start"].strftime("%Y-%m"), "month"),
    }


# The accuracy record is shown only once it rests on this much (docs/IMPROVEMENT_PLAN_2026-10.md item 3): a share computed from a
# handful of orders proves nothing. Until then the counts are shown, the percentages are not.
RECORD_MIN_WEEKS = 8
RECORD_MIN_JUDGED = 30


def accuracy_record(forecast_rows: list[dict], rec_rows: list[dict]) -> dict:
    """The record to show a prospect or a client: how often the restock quantity was about right (within RIGHT_SIZE_TOLERANCE of the
    need), and the forecast miss against a plain 4-week average. `ready` is False until RECORD_MIN_WEEKS weeks and RECORD_MIN_JUDGED
    judged orders; the shares are None until then. Orders whose product ran out are left out of the share (the need is unknown)."""
    rec_rows, set_aside = judged_decisions(rec_rows)
    counts = {v: sum(1 for r in rec_rows if r["verdict"] == v) for v in VERDICTS}
    judged = len(rec_rows) - counts["unclear"]
    weeks = len({r["window_start"] for r in rec_rows})
    ready = weeks >= RECORD_MIN_WEEKS and judged >= RECORD_MIN_JUDGED
    forecast = forecast_scorecard(forecast_rows) if forecast_rows else {"wmape": None, "naive_wmape": None, "improvement_pct": 0}
    return {
        "ready": ready, "weeks": weeks, "judged": judged, **counts, **set_aside,
        "clients": len({r["organization_id"] for r in rec_rows if r.get("organization_id")}),
        "min_weeks": RECORD_MIN_WEEKS, "min_judged": RECORD_MIN_JUDGED, "tolerance_pct": round(RIGHT_SIZE_TOLERANCE * 100),
        "pct_right": _share(counts["right_sized"], judged) if ready else None,
        "forecast_wmape": forecast["wmape"] if ready else None,
        "naive_wmape": forecast["naive_wmape"] if ready else None,
        "improvement_pct": forecast["improvement_pct"] if ready else None,
    }


def uplift_check(rows: list[dict]) -> list[dict]:
    """Did the uplift come true? For each scored recommendation: the rate it was worked out from (weekly_rate, before the
    uplift), the uplift it applied (multiplier), and what really sold per week over the days it covered. Pooled by units:
      trend-driven  the uplift we predicted (average) against the lift sales really showed over the rate
      routine       the same lift, where we predicted none: how far off the base rate itself was, the yardstick for the above
    Left out: a product that ran out (sales understate demand), rows without a rate, and the repeats and stale-stock rows
    judged_decisions sets aside. A lift is None while nothing is left to pool."""
    kept, _ = judged_decisions(rows)
    out = []
    for driven in (True, False):
        part = [r for r in kept if bool(r.get("trend_driven")) is driven and r.get("verdict") != "unclear"
                and r.get("weekly_rate") and r.get("units_sold") is not None and r.get("window_end") and r.get("window_start")]
        rate = sum(r["weekly_rate"] for r in part)
        sold = sum(r["units_sold"] / max(1, (r["window_end"] - r["window_start"]).days) * 7 for r in part)
        out.append({
            "trend_driven": driven, "orders": len(part),
            "predicted_lift_pct": round((sum(r.get("multiplier", 1.0) for r in part) / len(part) - 1) * 100, 1) if part else None,
            "actual_lift_pct": round((sold / rate - 1) * 100, 1) if rate > 0 else None,
        })
    return out


def recommendation_scorecard(rows: list[dict]) -> dict:
    """Pools scored recommendations (each: verdict, rate_source, trend_driven, recommended_qty, needed_units; and, to count
    each decision once and leave out stale stock, product_id, window_start, window_end, stock_as_of: see judged_decisions)."""
    original = rows
    rows, set_aside = judged_decisions(rows)
    counts = {v: sum(1 for r in rows if r["verdict"] == v) for v in VERDICTS}
    judged = len(rows) - counts["unclear"]

    def group(key_fn, label):
        buckets: dict = defaultdict(list)
        for r in rows:
            buckets[key_fn(r)].append(r)
        out = []
        for key in sorted(buckets, key=str):
            part = buckets[key]
            right = sum(1 for r in part if r["verdict"] == "right_sized")
            part_judged = sum(1 for r in part if r["verdict"] != "unclear")
            out.append({label: key, "scored": len(part), "right_sized": right, "pct_right": _share(right, part_judged)})
        return out

    return {
        "scored": len(rows),
        **counts,
        **set_aside,
        "pct_right": _share(counts["right_sized"], judged),
        "units_over": sum(max(0, r["recommended_qty"] - r["needed_units"]) for r in rows if r["verdict"] != "unclear"),
        "units_short": sum(max(0, r["needed_units"] - r["recommended_qty"]) for r in rows),
        "by_rate_source": group(lambda r: r["rate_source"], "rate_source"),
        "by_trend_driven": group(lambda r: bool(r["trend_driven"]), "trend_driven"),
        "uplift_check": uplift_check(original),
    }
