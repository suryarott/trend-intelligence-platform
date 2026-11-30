"""The launch forecast (app/launch_forecast.py): a new product forecast from how the client's similar products sold after
their own launch, on crafted sales."""

from datetime import date, timedelta

from app.launch_forecast import (
    INFER_GAP_WEEKS,
    LAUNCH_WEEKS,
    MIN_CURVE_WEEKS,
    build_launch_forecast,
    known_launch,
    launch_curve,
)

TODAY = date(2026, 11, 26)  # a Thursday


def _daily(start: date, weekly: list[int]) -> list[dict]:
    """One row on the Monday of each week from `start`'s week, with that week's units, then a zero on its last Sunday so
    the final week counts as complete."""
    monday = start - timedelta(days=start.weekday())
    rows = [{"sale_date": monday + timedelta(weeks=i), "units_sold": u} for i, u in enumerate(weekly)]
    rows.append({"sale_date": monday + timedelta(weeks=len(weekly) - 1, days=6), "units_sold": 0})
    return rows


def test_a_given_date_wins_and_a_late_first_sale_counts_as_a_launch():
    begins = date(2026, 1, 5)
    assert known_launch(date(2026, 3, 2), date(2026, 3, 9), begins) == (date(2026, 3, 2), "given")
    late = begins + timedelta(weeks=INFER_GAP_WEEKS)
    assert known_launch(None, late, begins) == (late, "first_sale")
    # Selling from the start of the data: the launch is somewhere before it, unknown.
    assert known_launch(None, begins + timedelta(weeks=INFER_GAP_WEEKS) - timedelta(days=1), begins) == (None, None)
    assert known_launch(None, None, begins) == (None, None)


def test_the_curve_counts_weeks_from_the_launch_including_weeks_before_the_first_sale():
    launch = date(2026, 6, 1)  # a Monday
    rows = [{"sale_date": date(2026, 5, 25), "units_sold": 99}]  # a pre-order before launch: left out
    rows += _daily(launch + timedelta(weeks=2), [10, 20, 30, 30, 30, 30, 30, 30, 30, 30, 30])
    curve = launch_curve(rows, [], launch, TODAY)
    assert curve[:4] == [0, 0, 10, 20] and len(curve) == LAUNCH_WEEKS


def test_too_few_weeks_since_launch_is_no_curve():
    launch = TODAY - timedelta(weeks=MIN_CURVE_WEEKS)
    assert launch_curve(_daily(launch, [5] * (MIN_CURVE_WEEKS - 2)), [], launch, TODAY) is None
    assert launch_curve([], [], launch, TODAY) is None


def test_a_stockout_week_is_put_back_to_normal_not_read_as_a_slow_week():
    launch = date(2026, 6, 1)
    curve = launch_curve(_daily(launch, [10] * 10), [(date(2026, 6, 15), date(2026, 6, 21))], launch, TODAY)
    assert curve[2] == 10  # week 3 was out of stock all week and sold 10 on its Monday row; it is imputed from neighbours


def _analog(curve, similarity, name):
    return {"curve": curve, "similarity": similarity, "name": name}


def test_before_launch_each_week_is_the_weighted_middle_of_the_look_alikes_with_their_spread():
    launch = date(2027, 1, 4)
    analogs = [
        _analog([10.0] * 12, 0.9, "A"), _analog([20.0] * 12, 0.8, "B"), _analog([60.0] * 10, 0.6, "C"),
    ]
    result = build_launch_forecast(launch, analogs, TODAY)
    assert result["basis"] == "launch" and result["naive_weekly"] is None
    assert len(result["forecast"]) == 10  # up to the shortest look-alike, so every week has every look-alike
    first = result["forecast"][0]
    assert first == {"week_start": "2027-01-04", "week_of_launch": 1, "units": 20.0, "low": 10.0, "high": 60.0}
    assert result["total"] == {"units": 200.0, "low": 100.0, "high": 600.0, "weeks": 10}
    assert [a["name"] for a in result["analogs"]] == ["A", "B", "C"] and "curve" not in result["analogs"][0]


def test_the_weights_decide_the_middle():
    launch = date(2027, 1, 4)
    result = build_launch_forecast(launch, [_analog([10.0] * 8, 0.95, "A"), _analog([50.0] * 8, 0.6, "B")], TODAY)
    assert result["forecast"][0]["units"] == 10.0  # the closer look-alike holds more than half the weight


def test_after_launch_only_the_weeks_still_ahead_are_forecast():
    launch = date(2026, 11, 2)  # 4 weeks before TODAY's week
    result = build_launch_forecast(launch, [_analog(list(range(1, 13)), 0.9, "A"), _analog(list(range(1, 13)), 0.8, "B")], TODAY)
    assert result["forecast"][0]["week_start"] == "2026-11-30" and result["forecast"][0]["week_of_launch"] == 5
    assert len(result["forecast"]) == 8


def test_no_forecast_with_one_look_alike_or_once_the_curve_is_past():
    launch = date(2027, 1, 4)
    assert build_launch_forecast(launch, [_analog([10.0] * 12, 0.9, "A"), _analog(None, 0.8, "B")], TODAY) is None
    long_ago = TODAY - timedelta(weeks=20)
    assert build_launch_forecast(long_ago, [_analog([1.0] * 12, 0.9, "A"), _analog([2.0] * 12, 0.8, "B")], TODAY) is None
