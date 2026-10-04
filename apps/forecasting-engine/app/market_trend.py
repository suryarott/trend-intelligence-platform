"""From a product keyword's weekly Google Trends curve to one market-trend score.

The score (0-100, 50 = flat) is what apps/api reads from keyword_market_trends
to rank opportunities and size restocks (apps/api/app/market_trend.py), once a
rule version that uses it is published.

Three comparisons of the same curve, each a relative change:
  momentum_4w   last 4 weeks vs the 4 before
  momentum_12w  last 12 weeks vs the 12 before
  yoy           last 4 weeks vs the same 4 weeks a year ago (the seasonal check:
                Christmas interest is not a trend if it was just as high last Christmas)
Each is clamped to +-100%, blended 0.4 / 0.3 / 0.3 (yoy dropped, and the rest
re-weighted, when the curve is under a year long), and mapped onto 0-100.

[ASSUMPTION] The weights, the 15-point rising/falling band and the noise floor
below are starting values, not calibrated: tune them against pilot outcomes
(forecast_outcomes) before leaning on the score hard.
"""

from __future__ import annotations

from datetime import date

MIN_WEEKS = 60  # a bit over a year; under this there is no yoy and little else
MAX_ZERO_SHARE = 0.6  # mostly-zero curves are search-interest noise, not a trend
MIN_BASE = 5.0  # interest points: below this a % change is noise, so the base is floored here
WEIGHTS = {"momentum_4w": 0.4, "momentum_12w": 0.3, "yoy": 0.3}
RISING_AT, FALLING_AT = 60.0, 40.0


def _mean(xs: list[int]) -> float:
    return sum(xs) / len(xs)


def _change(recent: float, base: float) -> float:
    return (recent - base) / max(base, MIN_BASE)


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def compute_market_trend(series: list[tuple[date, int]]) -> dict | None:
    """{score, direction, metrics}, or None when the curve says nothing:
    too short, or mostly zeros (a keyword nobody searches)."""
    values = [v for _, v in series]
    if len(values) < MIN_WEEKS or max(values) == 0:
        return None
    if sum(1 for v in values if v == 0) / len(values) > MAX_ZERO_SHARE:
        return None

    parts = {
        "momentum_4w": _change(_mean(values[-4:]), _mean(values[-8:-4])),
        "momentum_12w": _change(_mean(values[-12:]), _mean(values[-24:-12])),
        "yoy": _change(_mean(values[-4:]), _mean(values[-56:-52])) if len(values) >= 56 else None,
    }
    used = {k: v for k, v in parts.items() if v is not None}
    blended = sum(WEIGHTS[k] * _clamp(v) for k, v in used.items()) / sum(WEIGHTS[k] for k in used)
    score = round(50 + 50 * blended, 1)
    direction = "rising" if score >= RISING_AT else "falling" if score <= FALLING_AT else "steady"
    return {
        "score": score,
        "direction": direction,
        "metrics": {
            **{k: round(v, 3) if v is not None else None for k, v in parts.items()},
            "level_12w": round(_mean(values[-12:]), 1),
            "peak": max(values),
            "weeks": len(values),
        },
    }
