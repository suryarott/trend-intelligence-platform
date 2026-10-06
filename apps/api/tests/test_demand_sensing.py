"""Demand-sensing rules (app/demand_sensing.py): selling faster than normal, search interest surging, a matched trend
accelerating, and the cooldown. Crafted values, no database."""

from datetime import date, timedelta

import pytest

from app.demand_sensing import detect_sales_surge, detect_search_surge, detect_trend_surge, within_cooldown

LAST_WEEK = date(2026, 9, 28)  # a Monday
TODAY = date(2026, 10, 6)  # eight days after that week ended


SURGE = [80, 82, 79, 81, 80, 83, 77, 80, 128]  # the 4 weeks before the last average exactly 80


def sales(weeks, promo=False, today=TODAY):
    return detect_sales_surge(weeks, LAST_WEEK, promo, today)


def test_a_week_far_above_the_usual_is_a_surge_with_the_numbers_in_plain_words():
    event = sales(SURGE)
    assert event["kind"] == "sales_surge"
    assert event["headline"] == "Selling 60% faster than usual: 128 last week against about 80."
    assert event["details"] == {"last_week": 128, "usual": 80, "pct": 60, "week_start": "2026-09-28"}


@pytest.mark.parametrize("weeks,why", [
    ([80, 82, 79, 81, 80, 83, 78, 81, 110], "only 36% up: below the 1.5x line"),
    ([80, 82, 79, 81, 80, 83, 78], "too few weeks to know what normal is"),
    ([2, 3, 2, 3, 2, 3, 2, 3, 9], "a product this slow has no reliable normal"),
    ([80, 82, 79, 81, 80, 83, 78, 81, 85], "a normal week"),
])
def test_ordinary_or_unprovable_weeks_are_not_surges(weeks, why):
    assert sales(weeks) is None, why


def test_a_product_that_always_bounces_does_not_surge_every_time_it_bounces_up():
    bouncy = [40, 120, 50, 130, 45, 125, 60, 110, 190]  # a swing of 80 either way is normal here
    assert sales(bouncy) is None


def test_a_promotion_week_is_expected_to_spike_and_is_left_alone():
    assert sales(SURGE, promo=True) is None


def test_old_news_is_not_raised_once_the_last_complete_week_ended_more_than_two_weeks_ago():
    ended = LAST_WEEK + timedelta(days=6)
    assert sales(SURGE, today=ended + timedelta(days=14)) is not None
    assert sales(SURGE, today=ended + timedelta(days=15)) is None


def test_search_interest_climbing_fast_and_ahead_of_last_year_is_a_surge():
    event = detect_search_surge(score=78, direction="rising", momentum_4w=0.42, yoy=0.35)
    assert event["kind"] == "search_surge" and "up 42%" in event["headline"]
    assert event["details"] == {"score": 78.0, "momentum_4w_pct": 42, "yoy_pct": 35}
    assert detect_search_surge(78, "rising", 0.42, None)["details"]["yoy_pct"] is None  # a short history: no yearly check, still counted


@pytest.mark.parametrize("args", [
    (78, "steady", 0.42, 0.35), (60, "rising", 0.42, 0.35), (78, "rising", 0.2, 0.35), (78, "rising", None, 0.35),
    (None, "rising", 0.42, 0.35), (78, "rising", 0.42, 0.02),
])
def test_search_interest_that_is_steady_weak_or_just_the_season_returning_is_not_a_surge(args):
    assert detect_search_surge(*args) is None


def test_a_matched_trend_that_raised_the_restock_plan_is_a_trend_surge():
    event = detect_trend_surge(1.3, True, "Whey protein isolate")
    assert event["kind"] == "trend_surge" and "“Whey protein isolate”" in event["headline"] and "raised about 30%" in event["headline"]
    assert "A trend that matches this product" in detect_trend_surge(1.3, True, None)["headline"]


@pytest.mark.parametrize("args", [(1.2, True, "x"), (1.5, False, "x"), (None, True, "x")])
def test_a_small_or_routine_uplift_is_not_a_trend_surge(args):
    assert detect_trend_surge(*args) is None


def test_the_same_kind_is_not_raised_again_within_four_weeks():
    this_week = date(2026, 10, 5)
    assert within_cooldown(date(2026, 9, 21), this_week) is True  # 2 weeks ago
    assert within_cooldown(this_week - timedelta(days=28), this_week) is False  # exactly 28 days: quiet period is over
    assert within_cooldown(None, this_week) is False
