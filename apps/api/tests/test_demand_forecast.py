"""The unit forecast from a client's own sales (app/demand_forecast.py): weekly totals, clean-up for stockouts,
promotions and returns, a naive baseline, a backtest on held-out weeks, a range, and the honest 'not enough
data yet'. Pure maths on crafted series: no database, no network."""

import random
from datetime import date, timedelta

import pytest

from app import demand_forecast as df

MONDAY = date(2025, 1, 6)  # a Monday


def daily_rows(weekly_units, start=MONDAY, promo_weeks=(), returns=None):
    """One row a day: each week's units spread over its 7 days."""
    rows = []
    for w, units in enumerate(weekly_units):
        for d in range(7):
            day = start + timedelta(weeks=w, days=d)
            share = units // 7 + (1 if d < units % 7 else 0)
            rows.append({"sale_date": day, "units_sold": share, "returned_units": (returns or {}).get(day), "promo": "Sale" if w in promo_weeks else None})
    return rows


def today_after(weeks, start=MONDAY):
    return start + timedelta(weeks=weeks, days=3)  # mid-week, so the last full week has just ended


# --- weekly totals ------------------------------------------------------------------------------


def test_daily_sales_become_monday_weeks_net_of_returns():
    rows = daily_rows([70, 70], returns={MONDAY: 5, MONDAY + timedelta(days=9): 2})
    weeks = df.build_weeks(rows, [], today_after(2))
    assert [(w.start, w.units) for w in weeks] == [(MONDAY, 65), (MONDAY + timedelta(weeks=1), 68)]


def test_weeks_with_no_sales_between_the_first_and_last_sale_count_as_zero():
    rows = [r for r in daily_rows([70, 0, 70]) if r["units_sold"] > 0]  # the middle week has no rows at all
    weeks = df.build_weeks(rows, [], today_after(3))
    assert [w.units for w in weeks] == [70, 0, 70]


def test_a_week_the_data_stops_inside_is_left_out_so_it_is_not_read_as_a_slow_week():
    rows = daily_rows([70, 70, 70])
    for days_into_last_week, kept in ((1, 2), (4, 2), (5, 2), (6, 3)):  # the file ends Tuesday, Friday, Saturday, Sunday
        cut = [r for r in rows if r["sale_date"] <= MONDAY + timedelta(weeks=2, days=days_into_last_week)]
        assert len(df.build_weeks(cut, [], today_after(3))) == kept


def test_a_week_still_in_progress_today_is_never_used():
    rows = daily_rows([70, 70, 70])
    weeks = df.build_weeks(rows, [], MONDAY + timedelta(weeks=2, days=5))  # today is that last Saturday
    assert len(weeks) == 2


def test_stockout_and_promotion_days_are_counted_per_week():
    rows = daily_rows([70, 70, 70], promo_weeks=(1,))
    stockouts = [(MONDAY + timedelta(weeks=2, days=1), MONDAY + timedelta(weeks=2, days=3))]
    weeks = df.build_weeks(rows, stockouts, today_after(3))
    assert [(w.promo_days, w.stockout_days) for w in weeks] == [(0, 0), (7, 0), (0, 3)]


# --- cleaning --------------------------------------------------------------------------------------


def test_weeks_when_the_product_was_out_of_stock_are_not_read_as_low_demand():
    weekly = [100] * 30
    for w in (10, 11, 12):
        weekly[w] = 10  # out of stock: nothing to sell
    rows = daily_rows(weekly)
    out = [(MONDAY + timedelta(weeks=w), MONDAY + timedelta(weeks=w, days=6)) for w in (10, 11, 12)]
    with_info = df.build_forecast(rows, out, today_after(30))
    without = df.build_forecast(rows, [], today_after(30))
    assert with_info["quality"]["stockout_weeks_adjusted"] == 3
    series = [h["clean"] for h in with_info["history"]]
    assert all(95 <= series[w] <= 105 for w in (10, 11, 12))  # filled in from the weeks around them
    assert without["history"][10]["clean"] == 10  # unaware, the dip stays
    assert abs(with_info["baseline_weekly"] - 100) < 5


def test_a_promotion_is_separated_from_the_normal_rate_and_its_uplift_is_measured():
    weekly = [100] * 30
    for w in (14, 15):
        weekly[w] = 300
    rows = daily_rows(weekly, promo_weeks=(14, 15))
    result = df.build_forecast(rows, [], today_after(30))
    assert result["quality"]["promo_weeks_adjusted"] == 2
    assert result["quality"]["promo_uplift_pct"] == pytest.approx(200, abs=10)  # a promo week sold about 3x normal
    assert all(95 <= result["history"][w]["clean"] <= 105 for w in (14, 15))
    assert abs(result["baseline_weekly"] - 100) < 5
    ignoring = df.build_forecast(daily_rows(weekly), [], today_after(30))  # no promo tags: the spike pollutes the history
    assert ignoring["history"][14]["clean"] == 300


def test_returns_are_taken_off_the_demand():
    returns = {MONDAY + timedelta(weeks=w, days=0): 20 for w in range(30)}  # 20 units sent back every week
    result = df.build_forecast(daily_rows([100] * 30, returns=returns), [], today_after(30))
    assert result["quality"]["returned_units"] == 600
    assert abs(result["baseline_weekly"] - 80) < 3


# --- the forecast, the baseline and the backtest -------------------------------------------------


def test_not_enough_history_says_how_much_more_is_needed():
    result = df.build_forecast(daily_rows([50] * 8), [], today_after(8))
    assert result["state"] == "insufficient"
    assert result["weeks_of_history"] == 8 and result["weeks_needed"] == 4  # 12 weeks are needed in all
    assert "forecast" not in result or result["forecast"] == []
    assert df.build_forecast([], [], date(2026, 10, 5))["state"] == "insufficient"


def test_a_steady_product_is_forecast_at_its_rate_with_a_range_around_it():
    rng = random.Random(7)
    weekly = [round(rng.gauss(100, 12)) for _ in range(60)]
    result = df.build_forecast(daily_rows(weekly), [], today_after(60))
    assert result["state"] == "ready" and len(result["forecast"]) == 12
    for point in result["forecast"]:
        assert point["low"] <= point["units"] <= point["high"]
        assert 90 <= point["units"] <= 110
    assert result["forecast"][0]["week_start"] == (MONDAY + timedelta(weeks=60)).isoformat()
    first, last = result["forecast"][0], result["forecast"][-1]
    assert (last["high"] - last["low"]) >= (first["high"] - first["low"])  # further out is less certain


def test_the_range_really_contains_most_of_what_happens_next():
    """Honest uncertainty: an '80% range' should hold about four times in five, for a flat and for a trending product,
    neither too tight (surprising people) nor too wide (saying nothing)."""
    for label, make in (
        ("flat", lambda rng, i: round(rng.gauss(100, 15))),
        ("trending", lambda rng, i: round(50 + 2 * i + rng.gauss(0, 10))),
    ):
        inside = total = 0
        for seed in range(25):
            rng = random.Random(seed + (0 if label == "flat" else 1000))
            weekly = [make(rng, i) for i in range(76)]
            result = df.build_forecast(daily_rows(weekly[:60]), [], today_after(60))
            for point, actual in zip(result["forecast"], weekly[60:]):
                total += 1
                inside += point["low"] <= actual <= point["high"]
        assert total == 300 and 0.72 <= inside / total <= 0.90, (label, inside / total)


def test_a_trending_product_is_forecast_to_keep_trending_and_beats_the_naive_baseline():
    weekly = [40 + 4 * w for w in range(40)]  # +4 units every week
    result = df.build_forecast(daily_rows(weekly), [], today_after(40))
    naive = sum(weekly[-4:]) / 4
    assert result["forecast"][0]["units"] > naive  # carries the climb on
    assert result["method"] in ("trend", "smoothing")
    accuracy = result["accuracy"]
    assert accuracy["naive_wmape"] > accuracy["wmape"] and accuracy["improvement_pct"] > 0


def test_a_yearly_pattern_is_used_once_there_are_two_full_years_of_history():
    """A surge in weeks 47-51 of every year. The history ends at week 148, three weeks before the third surge: the
    first two surges are what the forecast learns (and is checked) on, so it knows the third is coming."""
    weekly = [100 + (150 if 47 <= (w % 52) <= 51 else 0) for w in range(148)]
    result = df.build_forecast(daily_rows(weekly), [], today_after(148))
    assert result["method"] == "last year"
    units = [p["units"] for p in result["forecast"]]
    assert units[0] < 130 and max(units) > 220  # flat now, the surge arrives a few weeks out
    flat = df.build_forecast(daily_rows(weekly[:98]), [], today_after(98))  # only one surge seen: it cannot be checked yet
    assert flat["method"] != "last year"


def test_the_baseline_is_the_simple_recent_average_and_accuracy_is_measured_on_weeks_held_back():
    result = df.build_forecast(daily_rows([100] * 40), [], today_after(40))
    accuracy = result["accuracy"]
    assert result["method"] == "recent average"  # nothing beats the simple answer on a flat product: so it is used
    assert accuracy["wmape"] == 0 and accuracy["bias_pct"] == 0 and accuracy["improvement_pct"] == 0
    assert accuracy["test_weeks"] == 12 and accuracy["forecasts_checked"] > 0


def test_accuracy_figures_on_a_crafted_series():
    # Alternating 90/110 around 100: the recent average is always within 10 of the next week.
    weekly = [90, 110] * 20
    accuracy = df.build_forecast(daily_rows(weekly), [], today_after(40))["accuracy"]
    assert 0.05 <= accuracy["wmape"] <= 0.15 and abs(accuracy["bias_pct"]) < 10
    assert accuracy["mape"] == pytest.approx(accuracy["wmape"], abs=0.03)


def test_a_product_that_stopped_selling_is_forecast_near_zero_without_dividing_by_zero():
    weekly = [30] * 20 + [0] * 20
    result = df.build_forecast(daily_rows(weekly), [], today_after(40))
    assert result["state"] == "ready" and result["forecast"][0]["units"] < 3
    never = df.build_forecast(daily_rows([0] * 30), [], today_after(30))
    assert never["accuracy"]["wmape"] is None  # nothing sold, so a percentage miss is not defined
    assert never["baseline_weekly"] == 0


def test_the_forecast_is_never_negative():
    weekly = [200 - 9 * w for w in range(22)]  # falling steeply towards zero
    result = df.build_forecast(daily_rows(weekly), [], today_after(22))
    assert all(p["units"] >= 0 and p["low"] >= 0 for p in result["forecast"])


def test_every_forecast_names_its_method_and_the_data_it_used():
    result = df.build_forecast(daily_rows([100] * 30), [], today_after(30))
    assert result["weeks_of_history"] == 30
    assert result["data_through"] == (MONDAY + timedelta(weeks=30, days=-1)).isoformat()
    assert result["method"] in ("recent average", "smoothing", "trend", "last year")
    assert len(result["history"]) == 30 and {"week_start", "units", "clean"} <= set(result["history"][0])


def test_sales_data_that_ended_long_ago_is_not_used_to_forecast_the_next_weeks():
    old = df.build_forecast(daily_rows([100] * 30), [], today_after(30) + timedelta(weeks=8))  # the data ended 8 weeks ago
    assert old["state"] == "stale" and old["age_days"] > 42 and old["data_through"] == (MONDAY + timedelta(weeks=30, days=-1)).isoformat()
    assert "forecast" not in old
    recent = df.build_forecast(daily_rows([100] * 30), [], today_after(30) + timedelta(weeks=3))  # three weeks ago: still fine
    assert recent["state"] == "ready"



# --- the early read for a product with too few weeks ---------------------------------------------------


def early(weekly, today_weeks=None):
    result = df.build_forecast(daily_rows(weekly), [], today_after(today_weeks or len(weekly)))
    return result


def test_a_product_with_eight_weeks_gets_a_rough_early_read_not_a_proper_forecast():
    result = early([50, 52, 48, 51, 49, 50, 53, 47])
    assert result["state"] == "insufficient" and result["weeks_needed"] == 4  # still says it needs 12 weeks
    e = result["early"]
    assert e["method"] == "early read" and e["basis"] == "early" and len(e["forecast"]) == 8 and e["weeks_used"] == 6
    assert e["baseline_weekly"] == pytest.approx(50, abs=2)
    assert e["forecast"][0]["week_start"] == (MONDAY + timedelta(weeks=8)).isoformat()
    for point in e["forecast"]:
        assert point["low"] < point["units"] < point["high"]
    assert result["data_through"] == (MONDAY + timedelta(weeks=8, days=-1)).isoformat()


def test_the_early_read_is_wider_the_fewer_weeks_it_has_and_widens_with_distance():
    three = early([50, 52, 48])["early"]["forecast"]
    six = early([50, 52, 48, 51, 49, 50])["early"]["forecast"]
    assert (three[0]["high"] - three[0]["low"]) > (six[0]["high"] - six[0]["low"])
    assert (six[-1]["high"] - six[-1]["low"]) > (six[0]["high"] - six[0]["low"])


@pytest.mark.parametrize("weekly", [[50, 52], [], [0, 0, 0, 0, 0]])
def test_too_few_weeks_or_no_sales_gives_no_early_read(weekly):
    assert early(weekly)["early"] is None


def test_a_part_week_at_launch_and_a_one_off_spike_do_not_move_the_level():
    assert early([15, 50, 50, 50, 50, 50])["early"]["baseline_weekly"] == pytest.approx(50, abs=1)  # launched on a Thursday
    assert early([50, 50, 300, 50, 50, 50])["early"]["baseline_weekly"] == pytest.approx(50, abs=1)


def test_no_early_read_from_sales_that_stopped_long_ago_and_none_once_there_are_twelve_weeks():
    stale = df.build_forecast(daily_rows([50] * 6), [], today_after(6) + timedelta(days=90))
    assert stale["early"] is None
    assert df.build_forecast(daily_rows([50] * 14), [], today_after(14))["state"] == "ready"


def test_the_early_range_is_conservative_for_steady_products_and_still_holds_for_noisy_ones():
    """Measured on 400 crafted products per setting: the range held the next 8 weeks about 91-100% of the time at a 10-20%
    week-to-week spread and 78-89% at 30-40%; an 80% range should not fall much below 80% anywhere."""
    rng = random.Random(11)
    for cv in (0.2, 0.3, 0.4):
        hit = total = 0
        for _ in range(250):
            k = rng.choice([3, 5, 8, 11])
            ys = [max(0.0, rng.gauss(100, cv * 100)) for _ in range(k + 8)]
            weeks = [df.Week(MONDAY + timedelta(weeks=i), v) for i, v in enumerate(ys[:k])]
            e = df.build_early_read(weeks, ys[:k])
            for i, point in enumerate(e["forecast"]):
                total += 1
                hit += point["low"] <= ys[k + i] <= point["high"]
        assert hit / total >= 0.74, (cv, hit / total)
