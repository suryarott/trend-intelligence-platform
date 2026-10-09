"""app/search_growth.py: the definitions the model and its baselines share. Checks known answers, that nothing
at an origin looks past it, and that the baseline is the production calculation."""

import math

import numpy as np
import pandas as pd

from app.connectors.dataforseo_clickstream import _growth_pct
from app.search_growth import FLOOR, GREW, MIN_ORIGIN, build, dense, month_label, precision_at_k, seasonal_outlook

FIRST = 24000  # month number of column 0 in these tests


def make(series: list[list[float]], category=None):
    volumes = np.array(series, dtype=float)
    n = len(series)
    return (FIRST, volumes, np.array(category if category is not None else [0] * n), np.full(n, 0.5), np.full(n, 0.2), np.full(n, 2.0))


def at(frame: pd.DataFrame, t: int, kw: int = 0) -> pd.Series:
    row = frame[(frame["t"] == FIRST + t) & (frame["kw"] == kw)]
    assert len(row) == 1, (t, kw, len(row))
    return row.iloc[0]


def test_a_flat_keyword_has_no_growth_anywhere():
    row = at(build(*make([[1000.0] * 40])), 30)
    assert row["g3"] == row["g6"] == row["g12"] == row["ly1"] == row["y"] == 0 and row["b_pct"] == 0
    assert math.isclose(row["lvl"], math.log(1000), rel_tol=1e-6)
    assert all(row[f"sh{k}"] == 0 for k in range(12))


def test_the_answer_is_the_next_three_months_against_the_last_three():
    frame = build(*make([[100.0] * 30 + [200.0] * 10]))
    # standing at month 29: months 30-32 average 200, months 27-29 average 100
    assert math.isclose(at(frame, 29)["y"], math.log(2), rel_tol=1e-5)
    # standing at month 31: the last three are 100, 200, 200 (average 166.7) and the next three are 200
    assert math.isclose(at(frame, 31)["y"], math.log(200 / (500 / 3)), rel_tol=1e-4)
    assert math.isclose(at(frame, 29)["g3"], 0, abs_tol=1e-6) and math.isclose(at(frame, 32)["g3"], math.log(2), rel_tol=1e-5)


def test_the_answer_is_unknown_when_the_next_three_months_have_not_happened_yet():
    frame = build(*make([[100.0] * 40]))
    assert frame["y"].notna().sum() == (frame["t"] <= FIRST + 36).sum()
    assert at(frame, 39)["y"] != at(frame, 39)["y"]  # NaN


def test_nothing_at_an_origin_uses_a_later_month():
    rng = np.random.default_rng(1)
    a = rng.uniform(100, 5000, size=(5, 60))
    b = a.copy()
    b[:, 41:] = rng.uniform(100, 5000, size=(5, 19))  # a different future after month 40
    fa, fb = build(*make(a.tolist())), build(*make(b.tolist()))
    features = [c for c in fa.columns if c not in ("y", "y_res")]  # the answers are the one thing that sees the future
    for t in (30, 38, 40):
        for kw in range(5):
            np.testing.assert_array_equal(at(fa, t, kw)[features].to_numpy(float), at(fb, t, kw)[features].to_numpy(float))
    assert at(fa, 30)["y"] == at(fb, 30)["y"]  # months 31-33 are unchanged
    assert at(fa, 38)["y"] != at(fb, 38)["y"] and at(fa, 40)["y"] != at(fb, 40)["y"]  # the answer is the one thing that sees the future


def test_a_month_with_no_figure_counts_as_the_floor_and_a_keyword_needs_a_year_of_figures_to_be_ranked():
    young = build(*make([[np.nan] * 20 + [500.0] * 20]))
    assert young["t"].min() == FIRST + 31  # twelve months of figures: months 20..31
    gap = [500.0] * 40
    gap[35] = np.nan
    row = at(build(*make([gap])), 36)
    assert math.isclose(row["sh1"], math.log(FLOOR) - row["lvl"], rel_tol=1e-5)
    assert math.isclose(row["p12"], 11 / 12, rel_tol=1e-5)
    tiny = [500.0] * 40
    tiny[35] = 3.0  # a real figure under the floor is still treated as the floor
    assert math.isclose(at(build(*make([tiny])), 36)["sh1"], math.log(FLOOR) - at(build(*make([tiny])), 36)["lvl"], rel_tol=1e-5)


def test_the_calendar_month_of_each_origin_is_right():
    frame = build(*make([[1000.0] * 40]))
    assert at(frame, 29)["moy"] == 6 and at(frame, 30)["moy"] == 7  # month number 24000 is a January
    assert at(frame, 35)["moy"] == 12 and at(frame, 36)["moy"] == 1


def test_asking_for_origins_outside_the_usable_range_changes_nothing():
    args = make([[1000.0] * 40])
    pd.testing.assert_frame_equal(build(*args), build(*args, origins=range(-5, 100)))


def test_small_keywords_are_not_ranked_and_nothing_is_ranked_before_the_earliest_origin():
    frame = build(*make([[50.0] * 40, [1000.0] * 40]))
    assert set(frame["kw"]) == {1}
    assert frame["t"].min() >= FIRST + MIN_ORIGIN
    assert build(*make([[50.0] * 40])).empty


def test_the_baseline_is_the_production_growth_calculation_on_the_same_twelve_months():
    rng = np.random.default_rng(2)
    series = rng.uniform(100, 9000, size=40).round()
    frame = build(*make([series.tolist()]))
    for t in (20, 33):
        oldest_first = [{"year": 2025, "month": i + 1, "search_volume": float(v)} for i, v in enumerate(series[t - 11 : t + 1])]
        assert math.isclose(at(frame, t)["b_pct"] * 100, _growth_pct(oldest_first), abs_tol=0.02)


def test_the_inverted_baseline_is_what_production_computed_before_the_fix():
    # twelve months, the last three doubled: the right reading is +100%, the old one compared the OLDEST three with the newest nine
    frame = build(*make([[100.0] * 29 + [200.0] * 3 + [200.0] * 8]))
    row = at(frame, 31)  # months 20..31: nine at 100 then three at 200
    assert math.isclose(row["b_pct"], 1.0, rel_tol=1e-5)
    assert math.isclose(row["b_inv"], (100 - (6 * 100 + 3 * 200) / 9) / ((6 * 100 + 3 * 200) / 9), rel_tol=1e-5)
    assert row["b_inv"] < 0 < row["b_pct"]
    # a steady ramp pins the windows exactly: the old code read a newest-first list's last three entries (months 20-22) against the other nine (23-31)
    ramp = [100.0 + 10 * i for i in range(40)]
    old_code = {"recent": sum(ramp[20:23]) / 3, "older": sum(ramp[23:32]) / 9}
    assert math.isclose(at(build(*make([ramp])), 31)["b_inv"], (old_code["recent"] - old_code["older"]) / old_code["older"], rel_tol=1e-5)


def test_last_years_window_is_what_a_purely_seasonal_keyword_does_next():
    series = [1000 * (1 + 0.5 * math.sin(2 * math.pi * i / 12)) for i in range(72)]
    frame = build(*make([series]))
    known = frame[frame["y"].notna()]
    assert len(known) > 30
    np.testing.assert_allclose(known["ly1"], known["y"], atol=1e-5)
    two_years = known[known["ly2"].notna()]
    assert len(two_years) > 10
    np.testing.assert_allclose(two_years["ly2"], two_years["y"], atol=1e-5)
    assert at(frame, 20)["ly2"] != at(frame, 20)["ly2"]  # NaN until two years back exists


def test_the_seasonal_rules_use_the_last_two_years_and_the_growth_beyond_them_is_what_is_left():
    seasonal = [1000 * (1 + 0.5 * math.sin(2 * math.pi * i / 12)) for i in range(72)]
    known = build(*make([seasonal])).query("y == y and ly2 == ly2")
    np.testing.assert_allclose(known["b_ly_mean"], known["y"], atol=1e-5)
    np.testing.assert_allclose(known["b_ly_min"], known["y"], atol=1e-5)
    np.testing.assert_allclose(known["y_res"], 0, atol=1e-5)  # a purely seasonal keyword has no growth beyond the season

    # a flat keyword that tripled in months 10-12 and again in months 30-32 (a rise that came back once)
    series = [100.0] * 80
    for months in ((10, 11, 12), (30, 31, 32)):
        for m in months:
            series[m] = 300.0
    frame = build(*make([series]))
    rise = math.log(3)
    row = at(frame, 41)  # last year's window followed origin 29 (tripled); two years back followed origin 17 (flat)
    assert math.isclose(row["ly1"], rise, rel_tol=1e-5) and math.isclose(row["ly2"], 0, abs_tol=1e-6)
    assert math.isclose(row["b_ly_mean"], rise / 2, rel_tol=1e-5)  # the average of the two years
    assert math.isclose(row["b_ly_min"], 0, abs_tol=1e-6)  # the weaker year: it did NOT rise in both
    assert math.isclose(row["y_res"], 0 - rise / 2, rel_tol=1e-5)  # it stayed flat, which is below what the season led us to expect
    row = at(frame, 29)  # no earlier year had a rise in this window, and the keyword tripled: all of that is beyond the season
    assert math.isclose(row["y"], rise, rel_tol=1e-5) and math.isclose(row["y_res"], rise, rel_tol=1e-5)
    young = at(frame, 21)  # only one year of look-back exists: both rules fall back to last year alone
    assert young["ly2"] != young["ly2"] and young["b_ly_min"] == young["b_ly_mean"] == young["ly1"] and math.isclose(young["ly1"], rise, rel_tol=1e-5)


def test_the_category_signal_averages_only_the_ranked_keywords_of_that_category():
    up = [100.0] * 30 + [400.0] * 10
    flat = [1000.0] * 40
    tiny = [20.0] * 32 + [90.0] * 8  # grows fast but stays under 100 a month, so it is never ranked and must not move the average
    frame = build(*make([up, flat, tiny], category=[0, 0, 0]))
    t = 33
    g_up, g_flat = at(frame, t, 0)["g3"], at(frame, t, 1)["g3"]
    assert math.isclose(at(frame, t, 0)["cat_g3"], (g_up + g_flat) / 2, rel_tol=1e-4)
    assert at(frame, t, 0)["cat_g3"] == at(frame, t, 1)["cat_g3"]
    other = build(*make([up, flat], category=[0, 1]))
    assert at(other, t, 0)["cat_g3"] == at(other, t, 0)["g3"]  # alone in its category
    assert 2 not in set(frame["kw"])


def test_dense_lines_up_months_and_leaves_gaps_empty():
    first, v = dense([{"months": [[100, 5.0], [102, 7.0]]}, {"months": [[101, 9.0]]}, {"months": []}])
    assert first == 100 and v.shape == (3, 3)
    np.testing.assert_array_equal(v[0], [5, np.nan, 7])
    np.testing.assert_array_equal(v[1], [np.nan, 9, np.nan])
    assert np.isnan(v[2]).all()


def test_precision_counts_the_share_of_the_top_picks_that_really_grew_each_month():
    big = GREW + 0.1
    frame = pd.DataFrame({
        "t": [1, 1, 1, 1, 2, 2, 2, 2],
        "y": [big, big, 0.0, -1.0, big, np.nan, 0.1, 0.0],  # the NaN is a row whose answer is not known yet; 0.1 grew, but not by 20%
        "score": [4, 3, 2, 1, 4, 3, 2, 1],
    })
    result = precision_at_k(frame, "score", k=2)
    assert result["by_month"] == {1: 1.0, 2: 0.5}
    assert math.isclose(result["precision"], 0.75)
    assert math.isclose(result["base_rate"], (2 / 4 + 1 / 3) / 2)
    assert math.isclose(result["mean_y_of_picks"], (big + (big + 0.1) / 2) / 2)
    assert math.isclose(GREW, math.log(1.2))


def test_precision_can_be_asked_about_growth_beyond_the_season_instead():
    frame = pd.DataFrame({"t": [1, 1, 1, 1], "y": [5.0, 5.0, 5.0, 5.0], "y_res": [0.5, np.nan, 0.5, -0.5], "score": [4, 3, 2, 1]})
    result = precision_at_k(frame, "score", k=2, answer="y_res")  # the row with no beyond-season answer is skipped, so the picks are scores 4 and 2
    assert result["by_month"] == {1: 1.0} and math.isclose(result["mean_y_of_picks"], 0.5) and math.isclose(result["base_rate"], 2 / 3)
    assert precision_at_k(frame, "score", k=2)["by_month"] == {1: 1.0}


def test_tied_scores_are_broken_without_favouring_the_first_rows_and_the_same_way_every_time():
    frame = pd.DataFrame({"t": [1] * 100, "y": [1.0] * 50 + [0.0] * 50, "score": [0.0] * 100})
    first = precision_at_k(frame, "score", k=50)["precision"]
    assert first == precision_at_k(frame, "score", k=50)["precision"]
    assert 0.2 < first < 0.8  # "first row wins" would give 1.0


# --- seasonal_outlook: the flag clients see ---------------------------------------------------------------------------------------
AUG = FIRST + 55  # an August (month numbers are year * 12 + month - 1, and FIRST is a January)


def yearly(base: float, peak: float, length: int = 56) -> list[tuple[int, float]]:
    """A keyword that sits at `base` and is at `peak` every September to November."""
    return [(FIRST + i, peak if i % 12 in (8, 9, 10) else base) for i in range(length)]


def test_a_stretch_that_rose_in_both_of_the_last_two_years_is_a_ramp_with_the_changes_reported():
    out = seasonal_outlook(yearly(100, 400))
    assert out["signal"] == "ramp" and out["as_of"] == AUG and out["searches_3m"] == 100
    assert out["last_year_pct"] == 300.0 and out["two_years_ago_pct"] == 300.0 and out["note"] is None and out["months_of_history"] == 56


def test_a_stretch_that_fell_in_both_years_is_a_dip():
    out = seasonal_outlook(yearly(400, 100))  # sits at 400 and drops to 100 every September to November
    assert out["signal"] == "dip" and out["last_year_pct"] == -75.0 and out["two_years_ago_pct"] == -75.0


def test_it_needs_both_years_and_a_flat_keyword_has_no_pattern():
    one_year = yearly(100, 100)
    for i in range(44, 47):  # September to November of last year only (indices 44-46); the year before stays flat
        one_year[i] = (FIRST + i, 400.0)
    out = seasonal_outlook(one_year)
    assert out["signal"] == "none" and out["last_year_pct"] == 300.0 and out["two_years_ago_pct"] == 0.0  # one year of the two is not a pattern
    one_dip = [(m, 100.0 if i in (44, 45, 46) else 400.0) for i, (m, _) in enumerate(yearly(400, 400))]  # fell only last year
    assert seasonal_outlook(one_dip)["signal"] == "none"
    assert seasonal_outlook([(FIRST + i, 500.0) for i in range(56)])["signal"] == "none"


def test_exactly_27_months_is_enough_and_a_read_needs_no_more_than_that():
    out = seasonal_outlook(yearly(100, 400, length=27))
    assert out["signal"] != "insufficient" and out["months_of_history"] == 27 and out["last_year_pct"] is not None


def test_the_flag_thresholds_are_a_rise_of_half_and_a_fall_of_a_third():
    assert seasonal_outlook(yearly(1000, 1500))["signal"] == "ramp"  # exactly +50% in both years
    assert seasonal_outlook(yearly(1000, 1490))["signal"] == "none"
    assert seasonal_outlook(yearly(1500, 1000))["signal"] == "dip"  # exactly a third lower (1000 / 1500)
    assert seasonal_outlook(yearly(1500, 1010))["signal"] == "none"


def test_it_says_why_it_cannot_read_a_keyword_instead_of_guessing():
    short = seasonal_outlook(yearly(100, 400, length=26)[1:])  # 25 months
    assert short["signal"] == "insufficient" and "27 months" in short["note"]
    gap = [m for m in yearly(100, 400) if m[0] != FIRST + 40]  # inside the 27 months it reads (indices 29-55)
    assert seasonal_outlook([m for m in yearly(100, 400) if m[0] != FIRST + 20])["signal"] == "ramp"  # a hole before them does not matter
    assert seasonal_outlook(gap)["signal"] == "insufficient" and "gaps" in seasonal_outlook(gap)["note"]
    small = seasonal_outlook(yearly(20, 80))
    assert small["signal"] == "insufficient" and "100 searches" in small["note"] and small["searches_3m"] == 20
    assert seasonal_outlook([])["signal"] == "insufficient"
    stale = seasonal_outlook(yearly(100, 400), as_of=AUG + 2)  # the batch has newer months than this keyword reports
    assert stale["signal"] == "insufficient" and "recent" in stale["note"]


def test_order_does_not_matter_and_a_figure_under_the_floor_counts_as_the_floor():
    months = yearly(100, 400)
    assert seasonal_outlook(months[::-1]) == seasonal_outlook(months)  # DataForSEO lists newest first
    low = [(m, 3.0 if i in (30, 31) else v) for i, (m, v) in enumerate(months)]
    out = seasonal_outlook(low)  # months 29-31 are 100, 3, 3: the 3s count as 10 each, so the base is (100 + 10 + 10) / 3 = 40 and September to November (400) is x10
    assert out["signal"] == "ramp" and out["two_years_ago_pct"] == 900.0


def test_the_outlook_reads_the_same_numbers_the_backtest_measured():
    rng = np.random.default_rng(5)
    series = rng.uniform(150, 6000, size=60).round()
    out = seasonal_outlook([(FIRST + i, v) for i, v in enumerate(series)])
    row = at(build(*make([series.tolist()])), 59)  # the newest month is the last origin
    assert math.isclose(out["last_year_pct"], (math.exp(row["ly1"]) - 1) * 100, abs_tol=0.06)
    assert math.isclose(out["two_years_ago_pct"], (math.exp(row["ly2"]) - 1) * 100, abs_tol=0.06)
    assert out["signal"] == ("ramp" if row["b_ly_min"] >= math.log(1.5) else "dip" if max(row["ly1"], row["ly2"]) <= -math.log(1.5) else "none")


def test_month_names():
    assert [month_label(FIRST + i) for i in (0, 5, 11, 12)] == ["Jan", "Jun", "Dec", "Jan"]
