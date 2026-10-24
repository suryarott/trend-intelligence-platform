"""Restock quantity: the original maths, the lead-time-aware version (rule v3.1), and taking a sales rate's own lift out
of the uplift (rule v3.1)."""

from types import SimpleNamespace

import pytest

from app.tasks.purchase_recommendation import _compute_recommendation, _lift_already_in_sales, _net_of_lift


def _inv(**kw):
    base = dict(current_stock=200, avg_weekly_sell_through=50, lead_time_days=28, safety_stock_days=14, moq=100)
    return SimpleNamespace(**{**base, **kw})


def _qty(inv, lead_time_aware):
    return _compute_recommendation(inv, 1.0, 8, 1.15, lead_time_aware=lead_time_aware)


def test_original_maths_ignores_lead_time():
    # 8 weeks x 50 + 14 days safety (100) - 200 stock = 300
    assert _qty(_inv(lead_time_days=7), False)["recommended_qty"] == _qty(_inv(lead_time_days=90), False)["recommended_qty"] == 300


def test_lead_time_aware_covers_what_sells_before_the_order_arrives():
    # (8 + 4 weeks) x 50 + 100 safety - 200 stock = 500, a full 4 weeks (200 units) more than before
    rec = _qty(_inv(), True)
    assert rec["projected_demand_units"] == 600 and rec["recommended_qty"] == 500
    # longer lead time -> bigger order; zero lead time -> same as the original
    assert _qty(_inv(lead_time_days=56), True)["recommended_qty"] == 700
    assert _qty(_inv(lead_time_days=0), True)["recommended_qty"] == 300


def test_lead_time_aware_still_rounds_up_to_moq_and_never_goes_negative():
    assert _qty(_inv(lead_time_days=29), True)["recommended_qty"] % 100 == 0
    assert _qty(_inv(current_stock=5000), True)["recommended_qty"] == 0


# --- a sales rate already carries the lift that has happened ---------------------------------------------------


def _forecast(weeks, baseline):
    """A ready forecast whose clean history is `weeks` (oldest first) and whose rate is `baseline`."""
    return {"state": "ready", "baseline_weekly": baseline, "history": [{"week_start": f"w{i}", "units": v, "clean": v} for i, v in enumerate(weeks)]}


@pytest.mark.parametrize("weeks,baseline,expected", [
    ([50] * 20, 50, 1.0),  # flat: nothing is in the rate yet
    ([40] * 16 + [80] * 4, 80, 2.0),  # doubled over the last 4 weeks: the earlier 12 weeks are the yardstick
    ([40] * 4 + [50] * 12 + [80] * 4, 75, 1.5),  # only the 12 weeks before the latest 4 count, not older ones
    ([60] * 16 + [30] * 4, 30, 1.0),  # falling: never treated as a negative lift
    ([0] * 12 + [5] * 4, 5, 1.0),  # nothing sold before: no yardstick
])
def test_how_far_the_sales_rate_already_runs_above_its_earlier_level(weeks, baseline, expected):
    assert _lift_already_in_sales(_forecast(weeks, baseline)) == pytest.approx(expected)


@pytest.mark.parametrize("forecast", [None, {"state": "insufficient"}, {"state": "stale"}, _forecast([50, 50, 50, 80, 80, 80, 80], 80)])
def test_no_ready_forecast_or_too_few_earlier_weeks_means_no_lift_is_assumed(forecast):
    assert _lift_already_in_sales(forecast) == 1.0


@pytest.mark.parametrize("multiplier,lift,expected", [
    (1.6, 1.0, 1.6),  # nothing in the rate yet: the whole uplift
    (1.6, 1.25, 1.28),  # part of it has happened: the rest
    (1.6, 2.0, 1.0),  # more than all of it has happened: no extra, but never below the baseline
    (1.6, 0.5, 1.6),  # a lift under 1 is not a reason to buy more
    (1.0, 1.4, 1.0),
])
def test_the_uplift_left_once_the_lift_in_the_rate_is_taken_out(multiplier, lift, expected):
    assert _net_of_lift(multiplier, lift) == pytest.approx(expected)
