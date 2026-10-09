"""app/connectors/dataforseo_keywords.py::_result_to_signal. The Google Ads search-volume response lists
months newest first (checked against the stored responses, 2026-10-08); the note said the opposite way round."""

from app.connectors.dataforseo_keywords import _result_to_signal


def item(volumes_oldest_first: list[int], newest_first: bool = True) -> dict:
    rows = [{"year": 2025 + (8 + i) // 12, "month": (8 + i) % 12 + 1, "search_volume": v} for i, v in enumerate(volumes_oldest_first)]
    return {"keyword": "camping gear", "search_volume": 10670, "monthly_searches": rows[::-1] if newest_first else rows}


def test_the_note_says_up_when_the_latest_months_are_higher_whichever_way_the_list_is_ordered():
    for newest_first in (True, False):
        text = _result_to_signal(item([100] * 9 + [200] * 3, newest_first))["raw_text"]
        assert "up 100% vs. the prior period" in text


def test_the_note_says_down_when_the_latest_months_are_lower():
    for newest_first in (True, False):
        text = _result_to_signal(item([200] * 9 + [100] * 3, newest_first))["raw_text"]
        assert "down 50% vs. the prior period" in text


def test_no_note_without_enough_months_and_a_row_without_a_keyword_is_dropped():
    assert "prior period" not in _result_to_signal(item([5, 6, 7]))["raw_text"]
    assert _result_to_signal({"keyword": "  ", "search_volume": 5}) is None
