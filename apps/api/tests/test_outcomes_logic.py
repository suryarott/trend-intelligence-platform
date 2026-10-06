"""The scoring maths for the outcome ledger (app/outcomes.py): verdicts on restock quantities, week-by-week forecast
scoring, and the pooled scorecards. Pure values, no database."""

from datetime import date

import pytest

from app.outcomes import forecast_scorecard, needed_units, recommendation_scorecard, recommendation_verdict, score_forecast_week


def test_the_need_is_what_sold_plus_safety_stock_less_what_was_on_hand_and_never_negative():
    assert needed_units(sold=300, safety_stock=40, stock_at_decision=100) == 240
    assert needed_units(sold=50, safety_stock=10, stock_at_decision=500) == 0


@pytest.mark.parametrize("qty,needed,moq,stockout_days,expected", [
    (240, 240, 1, 0, "right_sized"),
    (200, 240, 1, 0, "right_sized"),  # 40 short is 17% of 240: within the 20% tolerance
    (190, 240, 1, 0, "too_little"),  # 50 short is 21%
    (288, 240, 1, 0, "right_sized"),  # 48 over is exactly 20%
    (300, 240, 1, 0, "too_much"),
    (330, 240, 100, 0, "right_sized"),  # 90 over, but one MOQ of 100 of rounding is expected
    (350, 240, 100, 0, "too_much"),
    (0, 0, 1, 0, "right_sized"),  # said do not order, and none was needed
    (0, 80, 1, 0, "too_little"),  # said do not order, and it was needed
    (50, 0, 1, 0, "too_much"),  # ordered for nothing
    (500, 240, 1, 5, "unclear"),  # it ran out, so what sold understates the need
    (100, 240, 1, 5, "too_little"),  # it ran out and the order was short even of what sold
])
def test_verdict_on_a_recommended_quantity(qty, needed, moq, stockout_days, expected):
    assert recommendation_verdict(qty, needed, moq, stockout_days) == expected


def test_a_forecast_week_is_scored_against_the_actual_and_the_plain_average():
    scored = score_forecast_week(forecast=84, low=60, high=110, naive=70, actual=100)
    assert scored == {"abs_error": 16, "naive_abs_error": 30, "in_range": True}
    assert score_forecast_week(80, 60, 110, None, 120) == {"abs_error": 40, "naive_abs_error": None, "in_range": False}
    assert score_forecast_week(80, 60, 110, 70, 60)["in_range"] is True  # the edges count


def week(product="p1", start=date(2026, 9, 7), ahead=1, method="trend", forecast=100.0, actual=100.0, low=80.0, high=120.0, naive=100.0):
    s = score_forecast_week(forecast, low, high, naive, actual)
    return {"product_id": product, "week_start": start, "weeks_ahead": ahead, "method": method, "forecast": forecast, "actual": actual, **s}


def test_the_forecast_scorecard_pools_by_units_and_reports_bias_and_range_coverage():
    rows = [
        week(forecast=100, actual=90, naive=70),  # error 10 (naive 20), in range, over-forecast
        week(forecast=100, actual=130, naive=70, product="p2"),  # error 30 (naive 60), out of range (high 120)
        week(forecast=10, actual=10, naive=12, low=5, high=15, product="p2"),  # error 0 (naive 2)
    ]
    card = forecast_scorecard(rows)
    assert card["scored_weeks"] == 3 and card["products"] == 2
    assert card["wmape"] == pytest.approx(40 / 230, abs=1e-4)  # 40 units of miss over 230 sold
    assert card["naive_wmape"] == pytest.approx(82 / 230, abs=1e-4)
    assert card["improvement_pct"] == round((82 - 40) / 82 * 100)
    assert card["bias_pct"] == pytest.approx((10 - 30 + 0) / 230 * 100, abs=0.1)  # slightly low overall
    assert card["range_coverage"] == pytest.approx(2 / 3, abs=1e-4) and card["range_target"] == 0.8


def test_the_forecast_scorecard_splits_by_how_far_ahead_by_method_and_by_month():
    rows = [
        week(ahead=1, actual=100, forecast=95, method="trend", start=date(2026, 8, 31)),
        week(ahead=4, actual=100, forecast=70, method="trend", start=date(2026, 9, 7)),
        week(ahead=1, actual=100, forecast=100, method="look-alike", start=date(2026, 9, 14), product="p3"),
    ]
    card = forecast_scorecard(rows)
    by_ahead = {r["weeks_ahead"]: r for r in card["by_weeks_ahead"]}
    assert by_ahead[1]["scored"] == 2 and by_ahead[4]["scored"] == 1
    assert by_ahead[4]["wmape"] > by_ahead[1]["wmape"]  # farther ahead is less accurate
    assert {r["method"] for r in card["by_method"]} == {"trend", "look-alike"}
    assert [(r["month"], r["scored"]) for r in card["over_time"]] == [("2026-08", 1), ("2026-09", 2)]


def test_a_scorecard_with_nothing_sold_has_no_percentages_rather_than_a_division_by_zero():
    card = forecast_scorecard([week(forecast=0, actual=0, low=0, high=0, naive=0)])
    assert card["wmape"] is None and card["bias_pct"] is None and card["improvement_pct"] == 0
    empty = forecast_scorecard([])
    assert empty["scored_weeks"] == 0 and empty["wmape"] is None and empty["range_coverage"] is None


def rec(verdict, qty=100, needed=100, source="sales", driven=False):
    return {"verdict": verdict, "recommended_qty": qty, "needed_units": needed, "rate_source": source, "trend_driven": driven}


def test_the_recommendation_scorecard_counts_verdicts_and_leaves_unclear_ones_out_of_the_share_right():
    rows = [rec("right_sized"), rec("right_sized"), rec("too_much", qty=300, needed=100), rec("too_little", qty=20, needed=100), rec("unclear", qty=500, needed=100)]
    card = recommendation_scorecard(rows)
    assert (card["scored"], card["right_sized"], card["too_much"], card["too_little"], card["unclear"]) == (5, 2, 1, 1, 1)
    assert card["pct_right"] == 0.5  # 2 of the 4 that could be judged
    assert card["units_over"] == 200 and card["units_short"] == 80  # the unclear one adds to neither "over" nor "short"


def test_the_recommendation_scorecard_compares_sales_rates_with_typed_ones_and_trend_driven_with_routine():
    rows = [rec("right_sized", source="sales"), rec("right_sized", source="sales"), rec("too_much", qty=300, source="typed", driven=True), rec("right_sized", source="typed", driven=True)]
    card = recommendation_scorecard(rows)
    by_source = {r["rate_source"]: r for r in card["by_rate_source"]}
    assert by_source["sales"]["pct_right"] == 1.0 and by_source["typed"]["pct_right"] == 0.5
    by_driver = {r["trend_driven"]: r for r in card["by_trend_driven"]}
    assert by_driver[True]["scored"] == 2 and by_driver[False]["scored"] == 2


def test_an_empty_recommendation_scorecard_is_not_a_division_by_zero():
    card = recommendation_scorecard([])
    assert card["scored"] == 0 and card["pct_right"] is None and card["units_over"] == 0
