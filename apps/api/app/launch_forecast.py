"""A forecast for a product with no sales of its own yet, from how the client's similar products sold after their own launch.

Analog ("look-alike") launch forecasting: take the client's products most like this one (app/lookalikes.py) whose launch
date is known, line their sales up by weeks since launch, and forecast each week as the similarity-weighted median of
theirs, with the lowest and highest of them as the range. It needs launch dates, which a sales file cannot give, so a date is
known when the client gave it (products.launch_date, migration 0105) or, for an older product, when its first sale came
INFER_GAP_WEEKS or more after the client's sales data begins (a product already selling when the data begins has no
visible launch).

Rough by nature: new-product forecasts commonly miss by half. It is labelled as such, never used for a restock quantity,
and saved and scored like every forecast (basis 'launch') so its real accuracy shows on the Scorecard.

Pure functions on plain values (no database), tested in tests/test_launch_forecast.py. Same-organization products only
(BR-009/BR-010).
"""

from __future__ import annotations

from datetime import date, timedelta

from app.demand_forecast import build_weeks, clean_series

LAUNCH_VERSION = "lf-1"  # saved on every launch forecast; bump it when the maths changes
LAUNCH_WEEKS = 12  # the curve covers the first 12 weeks; from then the product's own forecast takes over (MIN_WEEKS)
MIN_CURVE_WEEKS = 8  # a look-alike counts only with this many complete weeks since its launch
MIN_ANALOGS = 2  # fewer than this and there is nothing to take a middle or a spread of
MAX_ANALOGS = 5
INFER_GAP_WEEKS = 8  # a first sale this long after the client's data begins is taken as the launch


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def known_launch(given: date | None, first_sale: date | None, data_begins: date | None) -> tuple[date | None, str | None]:
    """(launch date, 'given' | 'first_sale') or (None, None). A date the client gave always wins."""
    if given is not None:
        return given, "given"
    if first_sale is not None and data_begins is not None and first_sale >= data_begins + timedelta(weeks=INFER_GAP_WEEKS):
        return first_sale, "first_sale"
    return None, None


def launch_curve(rows: list[dict], stockouts: list[tuple[date, date | None]], launch: date, today: date) -> list[float] | None:
    """Units in each complete week since the launch week (week 1 = the launch week), stockout and promotion weeks put back to
    normal, at most LAUNCH_WEEKS of them; None when fewer than MIN_CURVE_WEEKS weeks are complete. Weeks between the launch
    and the first sale count as zero; sales dated before the launch are left out (pre-orders or a wrong date)."""
    start = _monday(launch)
    after = [r for r in rows if r["sale_date"] >= start]
    if not after:
        return None
    # An empty first day in the launch week anchors build_weeks there, so the weeks before the first sale are zeros.
    weeks = build_weeks([{"sale_date": start, "units_sold": 0}, *after], stockouts, today)
    if len(weeks) < MIN_CURVE_WEEKS:
        return None
    clean, _ = clean_series(weeks[:LAUNCH_WEEKS])
    return clean


def _weighted_median(values: list[tuple[float, float]]) -> float:
    """(value, weight) pairs -> the value at which half the weight is reached."""
    ordered = sorted(values)
    half = sum(w for _, w in ordered) / 2
    running = 0.0
    for value, weight in ordered:
        running += weight
        if running >= half:
            return value
    return ordered[-1][0]


def build_launch_forecast(launch: date, analogs: list[dict], today: date) -> dict | None:
    """`analogs`: [{curve (launch_curve), similarity, ...display fields}] best first. Forecasts the weeks from max(launch week,
    next Monday) up to the shortest look-alike curve (so every week has every look-alike), each the similarity-weighted median
    with the lowest and highest look-alike as its range; `total` is the same over those weeks taken together. None when fewer
    than MIN_ANALOGS have a curve or no week is left."""
    usable = [a for a in analogs if a.get("curve")][:MAX_ANALOGS]
    if len(usable) < MIN_ANALOGS:
        return None
    launch_week = _monday(launch)
    first = max(launch_week, _monday(today) + timedelta(weeks=1))
    indexes = range((first - launch_week).days // 7, min(len(a["curve"]) for a in usable))
    if not indexes:
        return None
    forecast = []
    for index in indexes:
        week = [(a["curve"][index], a["similarity"]) for a in usable]
        values = [v for v, _ in week]
        forecast.append({
            "week_start": (launch_week + timedelta(weeks=index)).isoformat(), "week_of_launch": index + 1,
            "units": round(_weighted_median(week), 1), "low": round(min(values), 1), "high": round(max(values), 1),
        })
    totals = [(sum(a["curve"][i] for i in indexes), a["similarity"]) for a in usable]
    return {
        "method": "launch look-alikes", "basis": "launch", "engine_version": LAUNCH_VERSION, "naive_weekly": None,
        "launch_date": launch.isoformat(), "forecast": forecast,
        "total": {"units": round(_weighted_median(totals), 1), "low": round(min(t for t, _ in totals), 1),
                  "high": round(max(t for t, _ in totals), 1), "weeks": len(forecast)},
        "analogs": [{k: v for k, v in a.items() if k != "curve"} for a in usable],
    }
