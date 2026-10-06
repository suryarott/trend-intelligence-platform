"""Suggested stockouts (app/stockout_detect.py): a gap in sales of a product that normally sells daily, with sales back
afterwards. Crafted daily series, no database."""

from datetime import date, timedelta

from app.stockout_detect import suggest_stockouts

START = date(2026, 1, 5)
TODAY = date(2026, 10, 6)


def series(days=180, per_day=3, gaps=(), start=START):
    """Daily rows of `per_day` units, with no rows at all on the days in `gaps` (a list of (offset, length))."""
    skip = {start + timedelta(days=o + i) for o, n in gaps for i in range(n)}
    return [{"sale_date": start + timedelta(days=d), "units_sold": per_day, "returned_units": 0, "promo": None}
            for d in range(days) if start + timedelta(days=d) not in skip]


def test_a_two_week_gap_in_a_busy_product_with_sales_back_afterwards_is_suggested():
    found = suggest_stockouts(series(gaps=[(100, 14)]), [], [], TODAY)
    assert len(found) == 1
    s = found[0]
    assert (s["start_date"], s["end_date"], s["days"]) == ((START + timedelta(days=100)).isoformat(), (START + timedelta(days=113)).isoformat(), 14)
    assert s["normal_per_week"] == 21 and "14 days" in s["reason"]


def test_a_gap_of_a_few_days_is_not_a_stockout():
    assert suggest_stockouts(series(gaps=[(100, 6)]), [], [], TODAY) == []
    assert len(suggest_stockouts(series(gaps=[(100, 7)]), [], [], TODAY)) == 1  # seven is the line


def test_a_slow_product_has_gaps_all_the_time_and_is_never_suggested():
    slow = [r for r in series(per_day=1) if (r["sale_date"] - START).days % 4 == 0]  # about one every 4 days
    assert suggest_stockouts(slow, [], [], TODAY) == []


def test_a_slow_product_with_long_quiet_spells_is_not_suggested_even_though_sales_come_back():
    """Seven units every tenth day (0.7 a day): nine empty days between sales is just how it sells."""
    slow = [{"sale_date": START + timedelta(days=d), "units_sold": 7, "returned_units": 0, "promo": None} for d in range(0, 180, 10)]
    assert suggest_stockouts(slow, [], [], TODAY) == []
    busy = [dict(r, units_sold=10) for r in slow]  # the same pattern at 1 a day is a different story
    assert len(suggest_stockouts(busy, [], [], TODAY)) >= 1


def test_a_product_that_simply_stopped_selling_is_not_a_stockout_because_sales_never_come_back():
    assert suggest_stockouts(series(days=120), [], [], TODAY + timedelta(days=60)) == []  # ends; no gap inside
    dead = series(days=100) + [{"sale_date": START + timedelta(days=100 + 30 + i), "units_sold": 0, "returned_units": 0, "promo": None} for i in range(10)]
    assert suggest_stockouts(dead, [], [], TODAY) == []


def test_a_gap_that_runs_to_the_end_of_the_data_is_left_alone_because_the_file_may_just_stop():
    assert suggest_stockouts(series(days=106, gaps=[(100, 6)]), [], [], TODAY) == []  # the last days are empty: could be unuploaded
    assert suggest_stockouts(series(days=120, gaps=[(100, 14)]), [], [], TODAY) == []  # 14 empty days at the very end


def test_sales_that_come_back_only_weakly_do_not_count_as_a_stockout():
    rows = series(days=180, gaps=[(100, 14)])
    weak = [dict(r, units_sold=1) if r["sale_date"] > START + timedelta(days=113) else r for r in rows]  # back at a third of the rate
    assert suggest_stockouts(weak, [], [], TODAY) == []


def test_a_gap_the_client_already_entered_or_dismissed_is_not_suggested_again():
    rows = series(gaps=[(100, 14), (150, 10)])
    entered = [(START + timedelta(days=105), START + timedelta(days=106))]  # overlaps the first gap
    dismissed = [(START + timedelta(days=150), START + timedelta(days=159))]  # exactly the second
    assert suggest_stockouts(rows, entered, dismissed, TODAY) == []
    only_second = suggest_stockouts(rows, entered, [], TODAY)
    assert len(only_second) == 1 and only_second[0]["days"] == 10
    open_ended = [(START + timedelta(days=95), None)]  # a stockout still open covers everything after it
    assert suggest_stockouts(rows, open_ended, [], TODAY) == []


def test_too_little_history_gives_no_suggestions_and_nor_does_no_history():
    assert suggest_stockouts(series(days=40, gaps=[(30, 8)]), [], [], TODAY) == []
    assert suggest_stockouts([], [], [], TODAY) == []


def test_returned_units_are_not_sales_so_a_day_of_only_returns_counts_as_no_sale():
    rows = series(gaps=[(100, 14)])
    rows += [{"sale_date": START + timedelta(days=100 + i), "units_sold": 2, "returned_units": 2, "promo": None} for i in range(14)]
    assert len(suggest_stockouts(rows, [], [], TODAY)) == 1


def test_a_gap_longer_than_three_months_is_more_likely_a_discontinued_or_seasonal_product():
    assert suggest_stockouts(series(days=330, gaps=[(100, 100)]), [], [], TODAY) == []


def test_newest_first_and_capped():
    rows = series(days=400, gaps=[(40 + 30 * i, 8) for i in range(12)])
    found = suggest_stockouts(rows, [], [], TODAY)
    assert len(found) == 10
    assert found[0]["start_date"] > found[-1]["start_date"]
