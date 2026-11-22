"""The monthly results rules (app/results.py): pure functions, no database."""

from datetime import date

import pytest

from app.results import (
    DEAD_STOCK_REDUCED,
    STOCKOUT_AVOIDED,
    classify,
    monthly_results,
    ordered_within,
    warning_window_end,
)

D = date(2026, 10, 5)


def test_window_end_stockout_is_the_lead_time():
    assert warning_window_end("stockout_risk", D, {"lead_time_days": 14}) == date(2026, 10, 19)


def test_window_end_overstock_is_the_last_day_of_the_named_weeks():
    assert warning_window_end("overstock_risk", D, {"need_weeks": 2}) == date(2026, 10, 18)
    assert warning_window_end("overstock_risk", D, {"need_weeks": 1.1}) == date(2026, 10, 12)  # 7.7 days rounds up to 8


def test_window_end_none_without_the_field():
    assert warning_window_end("stockout_risk", D, {}) is None
    assert warning_window_end("overstock_risk", D, {}) is None


def test_window_end_refuses_other_kinds():
    with pytest.raises(ValueError):
        warning_window_end("sales_surge", D, {})


def test_ordered_within_includes_both_ends():
    assert ordered_within([date(2026, 10, 5)], D, date(2026, 10, 19))
    assert ordered_within([date(2026, 10, 19)], D, date(2026, 10, 19))
    assert not ordered_within([date(2026, 10, 4), date(2026, 10, 20)], D, date(2026, 10, 19))
    assert not ordered_within([], D, date(2026, 10, 19))


@pytest.mark.parametrize("verdict, ordered, expected", [
    (False, True, STOCKOUT_AVOIDED),  # warned, ordered, did not run out
    (False, False, None),             # did not run out without an order: the warning may simply have been wrong
    (True, True, None),               # ordered but still ran out
    (None, True, None),               # too early to tell
])
def test_classify_stockout(verdict, ordered, expected):
    assert classify("stockout_risk", verdict, ordered) == expected


@pytest.mark.parametrize("verdict, ordered, expected", [
    (False, False, DEAD_STOCK_REDUCED),  # warned, held off ordering, the extra sold down
    (False, True, None),                 # ordered more anyway
    (True, False, None),                 # the extra is still there
    (None, False, None),
])
def test_classify_overstock(verdict, ordered, expected):
    assert classify("overstock_risk", verdict, ordered) == expected


def test_classify_refuses_other_kinds():
    with pytest.raises(ValueError):
        classify("trend_surge", False, True)


def row(kind, period_start, verdict, outcome=None, excess_value=None):
    return {"kind": kind, "period_start": period_start, "verdict": verdict, "outcome": outcome, "excess_value": excess_value}


def test_monthly_results_buckets_by_month_newest_first():
    rows = [
        row("stockout_risk", date(2026, 9, 7), False, STOCKOUT_AVOIDED),
        row("stockout_risk", date(2026, 10, 5), False, STOCKOUT_AVOIDED),
        row("stockout_risk", date(2026, 10, 12), True),
        row("stockout_risk", date(2026, 10, 19), None),
        row("overstock_risk", date(2026, 10, 5), False, DEAD_STOCK_REDUCED, 1000.5),
        row("overstock_risk", date(2026, 10, 12), False, DEAD_STOCK_REDUCED, 239.5),
        row("overstock_risk", date(2026, 10, 19), False, DEAD_STOCK_REDUCED, None),
        row("overstock_risk", date(2026, 10, 26), True),
    ]
    oct_, sep = monthly_results(rows)
    assert [oct_["month"], sep["month"]] == ["2026-10", "2026-09"]
    assert (oct_["stockout_warnings"], oct_["stockout_warnings_judged"], oct_["stockouts_avoided"], oct_["ran_out"]) == (3, 2, 1, 1)
    assert (oct_["overstock_warnings"], oct_["overstock_warnings_judged"], oct_["dead_stock_reduced"]) == (4, 4, 3)
    assert oct_["dead_stock_value"] == 1240.0
    assert oct_["dead_stock_unvalued"] == 1
    assert (sep["stockouts_avoided"], sep["overstock_warnings"], sep["dead_stock_value"]) == (1, 0, None)


def test_monthly_results_value_is_none_when_nothing_had_a_cost():
    [m] = monthly_results([row("overstock_risk", D, False, DEAD_STOCK_REDUCED, None)])
    assert m["dead_stock_value"] is None
    assert m["dead_stock_unvalued"] == 1


def test_monthly_results_empty():
    assert monthly_results([]) == []


def test_monthly_results_refuses_other_kinds():
    with pytest.raises(ValueError):
        monthly_results([row("search_surge", D, True)])
