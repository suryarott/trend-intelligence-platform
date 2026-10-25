"""A unit forecast from a client's own sales: how many a product will sell each week, with a range, and how well the
method has done on weeks it was not shown.

Pure maths on lists (no database, no network), so it is tested on crafted series (tests/test_demand_forecast.py).
Built from docs/ARTICLE_GAP_ANALYSIS.md, which takes its method advice from the demand-forecasting article:
  - start from a naive baseline (the average of the last four weeks) and use something fancier only when it beats it
    on weeks held back, never "in-sample";
  - clean the history before modelling: stockout weeks are not low demand, promotion weeks are not the normal rate,
    returned units are not demand;
  - say how sure it is (a range) and how well it has done (WMAPE, MAPE, bias).

Methods, simplest first (the first listed that is within MIN_GAIN of the best wins, so noise never buys complexity):
  recent average   mean of the last 4 weeks (the naive baseline)
  smoothing        exponential smoothing: recent weeks count more
  trend            damped-trend smoothing: carries a climb or a fall on, flattening out
  last year        the same week a year ago, scaled by how this year is running; only with 2+ years of history, and
                   checked on the weeks of the year before, so a surge that has only been seen once is not trusted
  slow seller      Teunter-Syntetos-Babai: how often a week sells at all and how many when it does, smoothed apart; only
                   for products that sell nothing in SLOW_ZERO_SHARE or more of their weeks, where averages of mostly
                   zeros mislead (df-2)
  search seasons   the recent level, shaped by how Google searches for the product moved over the same weeks last year;
                   for products with too little history of their own for "last year", when the search series covers it
                   (df-2)

ponytail: pure Python grid-searched smoothing, no statistics package; fine for hundreds of weeks per product. Upgrade
path when a client has thousands of SKUs or daily data: statsforecast (docs/FORECASTING_ENGINE_PLAN.md phase 3).
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

# Written on every saved forecast, so outcomes can be sliced by the code that produced them. Bump it when the maths changes.
ENGINE_VERSION = "df-2"  # df-2 (2026-10-25): slow-seller and search-season methods
MIN_WEEKS = 12  # below this there is not enough to forecast and check: say so
STALE_DAYS = 42  # sales data that ended more than 6 weeks ago says nothing about the next weeks: ask for newer data
HORIZON = 12  # weeks ahead
NAIVE_WEEKS = 4
BACKTEST_STEPS = 4  # each held-back week is forecast up to this many weeks ahead
MAX_TEST_WEEKS = 12
SEASON = 52
SEASONAL_MIN_WEEKS = 2 * SEASON + 8  # two years plus a margin: the first year to learn from, the second to check on
MIN_GAIN = 0.03  # a method must beat the simple average's miss by 3% to be chosen over it
# The range is sized from the same checks that picked the method, which makes it a little too tight for the future.
# Measured on 40 noisy flat and 40 noisy trending crafted series (an 80% range held 74% and 72% of the time); this
# factor brings it to about 80% (tests/test_demand_forecast.py keeps it honest). A calibration knob, not a law.
RANGE_INFLATION = 1.2
PROMO_DAYS = 3  # a week with this many promotion days is a promotion week
STOCKOUT_CENSOR_DAYS = 5  # this many days out of stock: the week tells us nothing about demand
IMPUTE_NEIGHBOURS = 4

METHOD_LABELS = {
    "naive": "recent average", "ses": "smoothing", "tsb": "slow seller", "holt": "trend", "search_season": "search seasons", "seasonal": "last year",
}
# The order _choose prefers when methods are within MIN_GAIN of each other: simplest first.
PREFERENCE = ("ses", "tsb", "holt", "search_season", "seasonal")
SLOW_ZERO_SHARE = 0.30  # a product selling nothing in this share of its weeks or more is a slow seller (TSB is tried)
SEASON_RATIO_CAP = (0.5, 2.0)  # a search-season factor is held within this range, like "last year"

# The early read for a product with too few weeks to forecast properly (EARLY_MIN_WEEKS to MIN_WEEKS - 1 of them): its
# recent level with a wide range from how much its weeks vary. Nothing here can be checked against held-back weeks (that
# is exactly what is missing), so it is labelled rough, never used for a restock quantity, and saved to the outcome
# ledger so its real accuracy is measured as the weeks pass.
EARLY_MIN_WEEKS = 3
EARLY_LEVEL_WEEKS = 6  # the level is the median of this many recent weeks (robust to a part-week at launch and to one-off spikes)
EARLY_HORIZON = 8
# 90th percentile of Student's t by degrees of freedom (n - 1): the fewer the weeks, the wider the range.
T90 = {2: 1.886, 3: 1.638, 4: 1.533, 5: 1.476, 6: 1.440, 7: 1.415}


@dataclass
class Week:
    start: date
    units: float  # net of returns
    returned: int = 0
    promo_days: int = 0
    stockout_days: int = 0


# --- weekly totals ----------------------------------------------------------------------------


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def build_weeks(rows: list[dict], stockouts: list[tuple[date, date | None]], today: date) -> list[Week]:
    """Daily sales rows ({sale_date, units_sold, returned_units, promo}) -> complete Monday weeks, empty weeks as zero.
    A week counts only when the data reaches its Sunday and the week is over in real time: a week the file stops inside
    would read as a slow week."""
    if not rows:
        return []
    by_week: dict[date, list[int]] = defaultdict(lambda: [0, 0])
    promo_days: dict[date, set[date]] = defaultdict(set)
    last = max(r["sale_date"] for r in rows)
    for r in rows:
        week = _monday(r["sale_date"])
        by_week[week][0] += int(r["units_sold"] or 0)
        by_week[week][1] += int(r.get("returned_units") or 0)
        if r.get("promo"):
            promo_days[week].add(r["sale_date"])
    first_week = min(by_week)
    last_week = _monday(last)
    end = last_week if (last >= last_week + timedelta(days=6) and last_week + timedelta(days=6) < today) else last_week - timedelta(weeks=1)
    weeks: list[Week] = []
    week = first_week
    while week <= end:
        units, returned = by_week.get(week, [0, 0])
        stock_days = _days_covered(week, stockouts, today)
        weeks.append(Week(week, max(0, units - returned), returned, len(promo_days.get(week, ())), stock_days))
        week += timedelta(weeks=1)
    return weeks


def _days_covered(week: date, periods: list[tuple[date, date | None]], today: date) -> int:
    days = 0
    for offset in range(7):
        day = week + timedelta(days=offset)
        if any(start <= day <= (end or today) for start, end in periods):
            days += 1
    return days


# --- cleaning ----------------------------------------------------------------------------------------


def clean_series(weeks: list[Week]) -> tuple[list[float], dict]:
    """The weekly series with stockout and promotion weeks put back to what the product normally sells."""
    raw = [w.units for w in weeks]
    clean: list[float | None] = []
    stock_weeks = promo_weeks = 0
    for w in weeks:
        value: float | None = w.units
        if w.stockout_days >= STOCKOUT_CENSOR_DAYS:
            value = None
            stock_weeks += 1
        elif w.stockout_days > 0:  # part of the week out of stock: scale up to a full week
            value = min(w.units * 7 / (7 - w.stockout_days), w.units * 2) if w.units else w.units
            stock_weeks += 1
        if w.promo_days >= PROMO_DAYS:
            value = None
            promo_weeks += 1
        clean.append(value)
    filled = [_impute(clean, i, raw[i]) if v is None else v for i, v in enumerate(clean)]
    promo_uplift = None
    promo_idx = [i for i, w in enumerate(weeks) if w.promo_days >= PROMO_DAYS and weeks[i].stockout_days < STOCKOUT_CENSOR_DAYS]
    if promo_idx:
        normal = sum(filled[i] for i in promo_idx) / len(promo_idx)
        if normal > 0:
            promo_uplift = round((sum(raw[i] for i in promo_idx) / len(promo_idx) / normal - 1) * 100)
    notes = {
        "stockout_weeks_adjusted": stock_weeks,
        "promo_weeks_adjusted": promo_weeks,
        "promo_uplift_pct": promo_uplift,
        "returned_units": sum(w.returned for w in weeks),
    }
    return filled, notes


def _impute(values: list[float | None], i: int, fallback: float) -> float:
    """The average of the nearest ordinary weeks on either side."""
    near: list[float] = []
    for step in range(1, len(values)):
        for j in (i - step, i + step):
            if 0 <= j < len(values) and values[j] is not None and len(near) < IMPUTE_NEIGHBOURS:
                near.append(values[j])
        if len(near) >= IMPUTE_NEIGHBOURS:
            break
    return sum(near) / len(near) if near else fallback


# --- methods -------------------------------------------------------------------------------------------


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _fit_naive(y: list[float]):
    level = _mean(y[-NAIVE_WEEKS:])
    return lambda h: [level] * h


def _fit_ses(y: list[float]):
    best = None
    for alpha in (0.1, 0.2, 0.3, 0.5, 0.7):
        level, sse = y[0], 0.0
        for v in y[1:]:
            sse += (v - level) ** 2
            level = alpha * v + (1 - alpha) * level
        if best is None or sse < best[0]:
            best = (sse, level)
    level = best[1]
    return lambda h: [level] * h


def _fit_holt(y: list[float]):
    best = None
    for alpha in (0.2, 0.4, 0.6):
        for beta in (0.1, 0.2):
            for phi in (0.8, 0.9):
                level = _mean(y[:3])
                trend = (_mean(y[3:6]) - level) / 3 if len(y) >= 6 else 0.0
                sse = 0.0
                for v in y[3:]:
                    predicted = level + phi * trend
                    sse += (v - predicted) ** 2
                    new_level = alpha * v + (1 - alpha) * (level + phi * trend)
                    trend = beta * (new_level - level) + (1 - beta) * phi * trend
                    level = new_level
                if best is None or sse < best[0]:
                    best = (sse, level, trend, phi)
    _, level, trend, phi = best
    return lambda h: [max(0.0, level + sum(phi ** k for k in range(1, step + 1)) * trend) for step in range(1, h + 1)]


def _fit_seasonal(y: list[float]):
    n = len(y)
    recent, a_year_ago = _mean(y[-8:]), _mean(y[n - 8 - SEASON : n - SEASON])
    ratio = min(2.0, max(0.5, recent / a_year_ago)) if a_year_ago > 0 else 1.0
    fallback = _mean(y[-NAIVE_WEEKS:])

    def forecast(h: int) -> list[float]:
        out = []
        for step in range(1, h + 1):
            idx = n + step - 1 - SEASON
            out.append(max(0.0, y[idx] * ratio) if 0 <= idx < n else fallback)
        return out

    return forecast


def _fit_tsb(y: list[float]):
    """Teunter-Syntetos-Babai: the chance that a week sells at all (p, updated every week) and how many it sells when it
    does (z, updated only on selling weeks), smoothed apart; the forecast is p x z. Grid-searched like the others."""
    nonzero = [v for v in y if v > 0]
    if not nonzero:
        return lambda h: [0.0] * h
    best = None
    for alpha in (0.1, 0.2, 0.3):
        for beta in (0.05, 0.1, 0.2):
            p, z, sse = len(nonzero) / len(y), _mean(nonzero), 0.0
            for v in y:
                sse += (v - p * z) ** 2
                if v > 0:
                    z += alpha * (v - z)
                    p += beta * (1 - p)
                else:
                    p += beta * (0 - p)
            if best is None or sse < best[0]:
                best = (sse, p * z)
    level = best[1]
    return lambda h: [level] * h


def _fit_search_season(y: list[float], starts: list[date], search: dict[date, float]):
    """The recent level (mean of the last NAIVE_WEEKS) times how Google searches for the product moved, a year earlier,
    from those weeks to each week ahead: a shape borrowed from a full year of search data when the product's own sales are
    too short for "last year". A week with no search reading a year earlier keeps the level."""
    level = _mean(y[-NAIVE_WEEKS:])
    year = timedelta(weeks=SEASON)
    then = [search.get(s - year) for s in starts[-NAIVE_WEEKS:]]
    base = _mean([v for v in then if v is not None]) if any(v is not None for v in then) else 0.0
    low, high = SEASON_RATIO_CAP

    def forecast(h: int) -> list[float]:
        out = []
        for step in range(1, h + 1):
            ahead = search.get(starts[-1] + timedelta(weeks=step) - year)
            ratio = min(high, max(low, ahead / base)) if ahead is not None and base > 0 else 1.0
            out.append(level * ratio)
        return out

    return forecast


def search_covers(starts: list[date], search: dict[date, float] | None) -> bool:
    """Search seasons can be tried when the search series covers the year before almost all of the product's weeks."""
    if not search or not starts:
        return False
    year = timedelta(weeks=SEASON)
    return sum(1 for s in starts if s - year in search) >= 0.9 * len(starts)


FITTERS = {"naive": _fit_naive, "ses": _fit_ses, "holt": _fit_holt, "seasonal": _fit_seasonal}


# --- the backtest ----------------------------------------------------------------------------------------


def _origins(n: int, seasonal: bool) -> list[int]:
    """The weeks the methods are checked from. A history of two years or more is checked over the last year
    (so a yearly pattern is tested on a whole cycle); a shorter one on the last third, at most 12 weeks."""
    if seasonal:
        return list(range(max(SEASON + 8, n - SEASON), n - 1))
    test_weeks = min(MAX_TEST_WEEKS, max(4, n // 3))
    return list(range(n - test_weeks, n - 1))


def backtest(y: list[float], fitters: dict | None = None) -> dict:
    """Forecast each held-back week from only the weeks before it, with every method; score the misses. `fitters`: the
    methods to try (default FITTERS; build_forecast adds the ones that apply to this product)."""
    fitters = fitters or FITTERS
    n = len(y)
    seasonal = n >= SEASONAL_MIN_WEEKS
    methods = [m for m in fitters if m != "seasonal" or seasonal]
    origins = _origins(n, seasonal)
    scores = {}
    for name in methods:
        errors: list[tuple[int, float, float]] = []  # (step, forecast - actual, actual)
        for t in origins:
            if t < 8:
                continue
            forecast = fitters[name](y[:t])(BACKTEST_STEPS)
            for step, f in enumerate(forecast, start=1):
                if t + step - 1 < n:
                    errors.append((step, f - y[t + step - 1], y[t + step - 1]))
        total = sum(a for _, _, a in errors)
        nonzero = [(e, a) for _, e, a in errors if a > 0]
        scores[name] = {
            "errors": errors,
            "wmape": (sum(abs(e) for _, e, _ in errors) / total) if total > 0 else None,
            "mape": (sum(abs(e) / a for e, a in nonzero) / len(nonzero)) if nonzero else None,
            "bias": (sum(e for _, e, _ in errors) / total) if total > 0 else None,
        }
    covered = {t + s - 1 for t in origins if t >= 8 for s in range(1, BACKTEST_STEPS + 1) if t + s - 1 < n}
    return {"scores": scores, "weeks_checked": len(covered), "seasonal_checked": seasonal}


def _choose(scores: dict) -> str:
    """The simplest method that is within MIN_GAIN of the best (the naive average unless something clearly beats it)."""
    ranked = {k: v["wmape"] for k, v in scores.items() if v["wmape"] is not None}
    if not ranked:
        return "naive"
    best = min(ranked.values())
    naive = ranked.get("naive", best)
    if naive <= best * (1 + MIN_GAIN) or naive - best < 1e-9:
        return "naive"
    for name in PREFERENCE:
        if name in ranked and ranked[name] <= best * (1 + MIN_GAIN):
            return name
    return "naive"


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lo, hi = int(math.floor(pos)), int(math.ceil(pos))
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def _range(errors: list[tuple[int, float, float]], level: float) -> tuple[float, float, float]:
    """(below, above, growth): the 10th and 90th percentile of what the method got wrong (actual - forecast), and how
    much bigger the misses are 4 weeks out than 1 week out (1 = they do not grow, capped at 2). The range widens with
    distance only as far as the checks show it should."""
    residuals = [-e for _, e, _ in errors]
    if len(residuals) < 6:
        spread = 1.28 * 0.35 * max(level, 1.0)  # too few checks to measure: assume a typical 35% miss
        return -spread, spread, 1.3
    by_step: dict[int, list[float]] = defaultdict(list)
    for step, e, _ in errors:
        by_step[step].append(abs(e))
    near, far = _mean(by_step.get(1, [])), _mean(by_step.get(BACKTEST_STEPS, []))
    growth = min(2.0, max(1.0, far / near)) if near > 0 else 1.0
    return _quantile(residuals, 0.10), _quantile(residuals, 0.90), growth


def _widening(step: int, growth: float) -> float:
    """1 at the first week, `growth` at the fourth, then 4% more for each further week."""
    if step <= BACKTEST_STEPS:
        return 1 + (growth - 1) * (step - 1) / (BACKTEST_STEPS - 1)
    return growth * (1 + 0.04 * (step - BACKTEST_STEPS))


# --- the whole thing ---------------------------------------------------------------------------------------


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def build_early_read(weeks: list[Week], y: list[float]) -> dict | None:
    """A rough look ahead for a product with EARLY_MIN_WEEKS to MIN_WEEKS - 1 clean weeks: flat at its recent level, with a
    range that is wide because the weeks are few. None when there is too little to say anything."""
    if not EARLY_MIN_WEEKS <= len(y) < MIN_WEEKS:
        return None
    recent = y[-EARLY_LEVEL_WEEKS:]
    n = len(recent)
    level = _median(recent)
    if level <= 0:
        return None
    mad = _median([abs(v - level) for v in recent])
    sd = max(1.4826 * mad, math.sqrt(level), 0.2 * level)  # at least counting noise, and at least a fifth of the level
    half = T90[n - 1] * sd * math.sqrt(1 + 1 / n)
    first_week = weeks[-1].start + timedelta(weeks=1)
    forecast = []
    for step in range(1, EARLY_HORIZON + 1):
        widen = 1 + 0.04 * (step - 1)
        forecast.append({
            "week_start": (first_week + timedelta(weeks=step - 1)).isoformat(), "units": round(level, 1),
            "low": round(max(0.0, level - half * widen), 1), "high": round(level + half * widen, 1),
        })
    return {
        "method": "early read", "basis": "early", "baseline_weekly": round(level, 2), "naive_weekly": round(level, 2),
        "engine_version": ENGINE_VERSION, "forecast": forecast, "weeks_used": n,
        "history": [{"week_start": w.start.isoformat(), "units": w.units, "clean": round(v, 1)} for w, v in zip(weeks, y)],
    }


def _fitters_for(weeks: list[Week], y: list[float], search: dict[date, float] | None) -> dict:
    """FITTERS plus the methods that apply to this product: slow seller when it sells nothing in SLOW_ZERO_SHARE of its weeks,
    search seasons when it is too short for "last year" and the search series covers it."""
    fitters = dict(FITTERS)
    if sum(1 for v in y if v <= 0) >= SLOW_ZERO_SHARE * len(y):
        fitters["tsb"] = _fit_tsb
    starts = [w.start for w in weeks]
    if len(y) < SEASONAL_MIN_WEEKS and search_covers(starts, search):
        fitters["search_season"] = lambda part: _fit_search_season(part, starts[: len(part)], search)
    return fitters


def build_forecast(rows: list[dict], stockouts: list[tuple[date, date | None]], today: date, horizon: int = HORIZON,
                   search: dict[date, float] | None = None) -> dict:
    """`search`: weekly Google interest for the product's search phrase by Monday (app/market_trend.py), optional."""
    weeks = build_weeks(rows, stockouts, today)
    base = {"weeks_of_history": len(weeks), "min_weeks": MIN_WEEKS}
    if len(weeks) < MIN_WEEKS:
        out = {"state": "insufficient", "weeks_needed": MIN_WEEKS - len(weeks), "early": None, **base}
        if weeks and (today - (weeks[-1].start + timedelta(days=6))).days <= STALE_DAYS:
            y, _ = clean_series(weeks)
            out["early"] = build_early_read(weeks, y)
            out["data_through"] = (weeks[-1].start + timedelta(days=6)).isoformat()
        return out

    data_through = weeks[-1].start + timedelta(days=6)
    if (today - data_through).days > STALE_DAYS:
        return {"state": "stale", "data_through": data_through.isoformat(), "age_days": (today - data_through).days, **base}

    y, quality = clean_series(weeks)
    fitters = _fitters_for(weeks, y, search)
    test = backtest(y, fitters)
    chosen = _choose(test["scores"])
    chosen_score, naive_score = test["scores"][chosen], test["scores"]["naive"]
    level_forecast = fitters[chosen](y)(horizon)
    q_low, q_high, growth = _range(chosen_score["errors"], _mean(y[-NAIVE_WEEKS:]))
    q_low, q_high = q_low * RANGE_INFLATION, q_high * RANGE_INFLATION
    first_week = weeks[-1].start + timedelta(weeks=1)
    forecast = []
    for step, f in enumerate(level_forecast, start=1):
        widen = _widening(step, growth)
        forecast.append(
            {
                "week_start": (first_week + timedelta(weeks=step - 1)).isoformat(),
                "units": round(f, 1),
                "low": round(max(0.0, f + q_low * widen), 1),
                "high": round(max(f, f + q_high * widen), 1),
            }
        )
        forecast[-1]["low"] = min(forecast[-1]["low"], forecast[-1]["units"])

    wmape, naive_wmape = chosen_score["wmape"], naive_score["wmape"]
    improvement = 0
    if wmape is not None and naive_wmape and naive_wmape > 0:
        improvement = max(0, round((naive_wmape - wmape) / naive_wmape * 100))
    bias = chosen_score["bias"]
    return {
        **base,
        "state": "ready",
        "method": METHOD_LABELS[chosen],
        "baseline_weekly": round(_mean([p["units"] for p in forecast[:NAIVE_WEEKS]]), 2),
        # What the plain 4-week average says for every future week: the yardstick each saved forecast is later scored against.
        "naive_weekly": round(_mean(y[-NAIVE_WEEKS:]), 2),
        "engine_version": ENGINE_VERSION,
        "forecast": forecast,
        "history": [
            {"week_start": w.start.isoformat(), "units": w.units, "clean": round(v, 1) if v != w.units else w.units}
            for w, v in zip(weeks, y)
        ],
        "data_through": data_through.isoformat(),
        "accuracy": {
            "wmape": None if wmape is None else round(wmape, 4),
            "mape": None if chosen_score["mape"] is None else round(chosen_score["mape"], 4),
            "bias_pct": None if bias is None else round(bias * 100, 1),
            "naive_wmape": None if naive_wmape is None else round(naive_wmape, 4),
            "improvement_pct": improvement,
            "test_weeks": test["weeks_checked"],
            "forecasts_checked": len(chosen_score["errors"]),
            # The raw totals behind the percentages, so several products can be pooled exactly (a big seller's miss
            # counts for more than a slow one's).
            "actual_units_checked": round(sum(a for _, _, a in chosen_score["errors"]), 1),
            "abs_error_units": round(sum(abs(e) for _, e, _ in chosen_score["errors"]), 1),
            "naive_abs_error_units": round(sum(abs(e) for _, e, _ in naive_score["errors"]), 1),
        },
        "quality": quality,
    }
