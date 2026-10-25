"""Demand sensing on a client's own products: noticing early that one is about to need attention, instead of waiting for the
next weekly review. Three kinds of event, each tied to one of the client's products:
  sales_surge   it sold much more last week than its recent normal (not a promotion week, not just a one-week blip in a
                product that always bounces around)
  search_surge  Google search interest for it is climbing fast, and not just because it is that time of year again
  trend_surge   a trend matched to it has raised the restock plan, or raised it further since the last time we said so
  stockout_risk it will run out before an order placed today could arrive, even counting what is already on order
  overstock_risk far more stock (on hand plus on order) than the coming weeks need, sooner when a matched trend is fading

Pure rules on plain values (no database), tested in tests/test_demand_sensing.py. The job that reads the data and stores
the events is app/tasks/demand_sensing.py. Every threshold is an [ASSUMPTION] in the sense the rest of this codebase uses:
a starting value, kept in one place, to be tuned from the first pilot events (and the outcome ledger).
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from app.price_events import money  # the email's and the web's money format

# --- selling faster than normal ---
MIN_WEEKS = 8  # history needed to know what normal is
BASELINE_WEEKS = 4  # normal = the 4 clean weeks before the last one
SURGE_RATIO = 1.5  # last week at least this many times normal
MIN_NORMAL = 5.0  # a product that sells under this a week has too noisy a normal to call a surge
MIN_RISE_UNITS = 10
SURGE_SIGMAS = 3.0  # and the rise must stand well above how much its weeks usually bounce
SALES_FRESH_DAYS = 14  # the last complete week must have ended this recently

# --- search interest ---
SEARCH_MIN_SCORE = 65.0
SEARCH_MIN_MOMENTUM = 0.30  # the last 4 weeks of searching against the 4 before, as a fraction
SEARCH_MIN_YOY = 0.10  # and ahead of the same weeks last year, so a yearly peak does not count

# --- a matched trend ---
TREND_MIN_MULTIPLIER = 1.25
# Said again only when the uplift has grown this much since the last trend_surge for the product. Before 2026-10-25 it was
# said again every COOLDOWN_DAYS for as long as the uplift stayed above the minimum: the same news, re-announced monthly.
TREND_STEP = 0.15
TREND_MEMORY_DAYS = 90  # an older trend_surge is forgotten: a trend that faded and came back is news again

# --- running out, or too much ---
# Too much: more weeks of cover than lead time + the cover window + this, or than lead time + the cover window alone when a
# matched trend is DECLINING or DORMANT (the demand the stock was bought for is leaving).
OVERSTOCK_EXTRA_WEEKS = 8
FADING_STAGES = ("DECLINING", "DORMANT")

COOLDOWN_DAYS = 28  # the same kind of event on the same product is not raised again within this many days
# Running out is urgent and changes week to week: said again after a week, not a month.
KIND_COOLDOWN_DAYS = {"stockout_risk": 7}

KINDS = ("sales_surge", "search_surge", "trend_surge", "stockout_risk", "overstock_risk")


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _sd(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    m = _mean(values)
    return math.sqrt(sum((v - m) ** 2 for v in values) / (len(values) - 1))


def detect_sales_surge(clean_weeks: list[float], last_week_start: date, last_week_promo: bool, today: date) -> dict | None:
    """`clean_weeks`: the weekly series with stockout and promotion weeks put back to normal (app/demand_forecast.py), the
    last entry being the last complete week, which started on `last_week_start`."""
    if len(clean_weeks) < MIN_WEEKS or last_week_promo:
        return None
    if (today - (last_week_start + timedelta(days=6))).days > SALES_FRESH_DAYS:
        return None
    last = clean_weeks[-1]
    before = clean_weeks[-1 - BASELINE_WEEKS : -1]
    normal = _mean(before)
    if normal < MIN_NORMAL or last < SURGE_RATIO * normal or last - normal < MIN_RISE_UNITS:
        return None
    bounce = max(_sd(clean_weeks[-1 - 2 * BASELINE_WEEKS : -1]), math.sqrt(normal))
    if last - normal < SURGE_SIGMAS * bounce:
        return None
    pct = round((last / normal - 1) * 100)
    return {
        "kind": "sales_surge",
        "headline": f"Selling {pct}% faster than usual: {round(last)} last week against about {round(normal)}.",
        "details": {"last_week": round(last), "usual": round(normal), "pct": pct, "week_start": last_week_start.isoformat()},
    }


def detect_search_surge(score: float | None, direction: str | None, momentum_4w: float | None, yoy: float | None) -> dict | None:
    if score is None or direction != "rising" or momentum_4w is None:
        return None
    if score < SEARCH_MIN_SCORE or momentum_4w < SEARCH_MIN_MOMENTUM:
        return None
    if yoy is not None and yoy < SEARCH_MIN_YOY:
        return None  # as high a year ago: the season, not a surge
    pct = round(momentum_4w * 100)
    return {
        "kind": "search_surge",
        "headline": f"Google searches for this product are up {pct}% over the last 4 weeks.",
        "details": {"score": round(score, 1), "momentum_4w_pct": pct, "yoy_pct": None if yoy is None else round(yoy * 100)},
    }


def detect_trend_surge(multiplier: float | None, trend_driven: bool, trend_name: str | None, last_multiplier: float | None = None) -> dict | None:
    """`last_multiplier`: the uplift the last trend_surge for this product reported, if one was raised in the last
    TREND_MEMORY_DAYS. A surge is news when the uplift first passes TREND_MIN_MULTIPLIER, or grows by TREND_STEP since."""
    if not trend_driven or multiplier is None or multiplier < TREND_MIN_MULTIPLIER:
        return None
    if last_multiplier is not None and multiplier < last_multiplier + TREND_STEP:
        return None
    pct = round((multiplier - 1) * 100)
    what = f"“{trend_name}”" if trend_name else "A trend that matches this product"
    verb = "is lifting demand further" if last_multiplier is not None else "is lifting demand"
    return {
        "kind": "trend_surge",
        "headline": f"{what} {verb}: the restock plan for this product is raised about {pct}%.",
        "details": {"multiplier": round(multiplier, 2), "trend_name": trend_name, "pct": pct},
    }


def detect_stockout_risk(on_hand: int | None, on_order: int, weekly_rate: float | None, multiplier: float, lead_time_days: int | None) -> dict | None:
    """Runs out before an order placed today could arrive: the stock position (on hand plus what is on order) lasts fewer days
    at the expected rate (the restock's own weekly rate times its trend uplift) than the supplier's lead time."""
    if on_hand is None or lead_time_days is None or not weekly_rate or weekly_rate <= 0:
        return None
    rate = weekly_rate * max(1.0, multiplier)
    days_left = (on_hand + on_order) / rate * 7
    if days_left >= lead_time_days:
        return None
    coming = f" even with the {on_order:,} on order" if on_order else ""
    return {
        "kind": "stockout_risk",
        "headline": f"Will run out in about {max(0, round(days_left))} days{coming}, before an order placed today could arrive ({lead_time_days} days).",
        "details": {"days_left": round(days_left, 1), "lead_time_days": lead_time_days, "on_hand": on_hand, "on_order": on_order, "weekly_rate": round(rate, 2)},
    }


def detect_overstock(
    on_hand: int | None, on_order: int, weekly_rate: float | None, multiplier: float, lead_time_days: int | None, window_weeks: int,
    rate_source: str | None, unit_cost: float | None = None, currency: str | None = None, fading_trend: str | None = None,
) -> dict | None:
    """Far more stock than the coming weeks need: the stock position covers more than lead time + the cover window +
    OVERSTOCK_EXTRA_WEEKS at the expected rate (only lead time + the window when `fading_trend` names a matched trend that is
    declining). A product whose own sales say it sells nothing, with stock, is not selling at all. `unit_cost` puts a value
    on the extra units."""
    if on_hand is None or lead_time_days is None:
        return None
    position = on_hand + on_order
    if position <= 0:
        return None
    worth = lambda units: f" (about {money(units * unit_cost, currency)} at cost)" if unit_cost is not None and currency else ""  # noqa: E731
    if not weekly_rate or weekly_rate <= 0:
        if rate_source != "sales":
            return None  # a typed rate of 0 is a guess; sales that show nothing are a fact
        return {
            "kind": "overstock_risk",
            "headline": f"Not selling: {position:,} units on hand or on order and no recent sales{worth(position)}.",
            "details": {"weeks_of_cover": None, "position": position, "need_weeks": round(lead_time_days / 7 + window_weeks, 1), "excess_units": position,
                        "excess_value": None if unit_cost is None else round(position * unit_cost, 2)},
        }
    rate = weekly_rate * max(1.0, multiplier)
    need_weeks = lead_time_days / 7 + window_weeks
    limit = need_weeks if fading_trend else need_weeks + OVERSTOCK_EXTRA_WEEKS
    weeks = position / rate
    if weeks <= limit:
        return None
    excess = position - math.ceil(rate * need_weeks)
    fading = f", and “{fading_trend}” is fading" if fading_trend else ""
    return {
        "kind": "overstock_risk",
        "headline": f"About {round(weeks)} weeks of stock: {excess:,} units more than the next {round(need_weeks)} weeks need{worth(excess)}{fading}.",
        "details": {
            "weeks_of_cover": round(weeks, 1), "position": position, "need_weeks": round(need_weeks, 1), "excess_units": excess,
            "excess_value": None if unit_cost is None else round(excess * unit_cost, 2), "fading_trend": fading_trend,
        },
    }


def within_cooldown(last_period_start: date | None, period_start: date, days: int = COOLDOWN_DAYS) -> bool:
    """True when the same kind of event was already raised for the product recently enough to stay quiet."""
    return last_period_start is not None and (period_start - last_period_start).days < days
