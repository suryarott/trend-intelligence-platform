"""app/connectors/dataforseo_clickstream.py::_growth_pct. DataForSEO lists the months newest first;
the first version read the list as oldest-first and reported the opposite of what happened."""

from app.connectors.dataforseo_clickstream import _growth_pct


def months(volumes_oldest_first: list[int], newest_first: bool) -> list[dict]:
    rows = [{"year": 2025 + (9 + i) // 12, "month": (9 + i) % 12 + 1, "search_volume": v} for i, v in enumerate(volumes_oldest_first)]
    return rows[::-1] if newest_first else rows


RISING = [100] * 9 + [200, 200, 200]  # twelve months, doubled in the last three
FALLING = [200] * 9 + [100, 100, 100]


def test_a_keyword_whose_last_three_months_doubled_grows_100_percent_whichever_way_the_list_is_ordered():
    for newest_first in (True, False):
        assert _growth_pct(months(RISING, newest_first)) == 100.0


def test_a_keyword_whose_last_three_months_halved_falls_50_percent_whichever_way_the_list_is_ordered():
    for newest_first in (True, False):
        assert _growth_pct(months(FALLING, newest_first)) == -50.0


def test_camping_gear_in_october_is_falling_not_booming():
    # the shape of the real response: summer high, autumn low, listed newest first
    summer_to_autumn = [9000, 9500, 12000, 14000, 16000, 20000, 22000, 21000, 13000, 9000, 7000, 6000]
    assert _growth_pct(months(summer_to_autumn, newest_first=True)) < -30


def test_unknown_is_none_not_zero():
    assert _growth_pct([]) is None
    assert _growth_pct(months([5, 6, 7], newest_first=True)) is None  # three months or fewer: nothing to compare
    assert _growth_pct(months([0] * 12, newest_first=True)) is None  # nothing before: a percentage is meaningless
