"""app/search_history.py: what the history response is turned into (shape from the 2026-10-08 probe)."""

from app.search_history import batches, month_number, parse_items


def response(items: list[dict]) -> dict:
    return {"tasks": [{"status_code": 20000, "cost": 0.0125, "result": [{"items_count": len(items), "items": items}]}]}


def item(word: str, newest_first: list[tuple[int, int, int | None]], cpc=0.5, competition=0.3) -> dict:
    return {"keyword": word, "keyword_info": {"cpc": cpc, "competition": competition,
                                              "monthly_searches": [{"year": y, "month": m, "search_volume": v} for y, m, v in newest_first]}}


def test_months_come_back_oldest_first_as_consecutive_numbers_even_though_the_api_lists_newest_first():
    body = response([item("dog bed", [(2026, 1, 300), (2025, 12, 200), (2025, 11, 100)])])
    (record,) = parse_items(["dog bed"], body)
    assert record["months"] == [[month_number(2025, 11), 100], [month_number(2025, 12), 200], [month_number(2026, 1), 300]]
    assert month_number(2026, 1) - month_number(2025, 12) == 1
    assert record["cpc"] == 0.5 and record["competition"] == 0.3


def test_a_keyword_the_api_returned_nothing_for_is_still_recorded_so_it_is_not_bought_again():
    body = response([item("dog bed", [(2026, 1, 300)])])
    records = parse_items(["dog bed", "zzqx nonsense"], body)
    assert [r["keyword"] for r in records] == ["dog bed", "zzqx nonsense"]  # the order we asked in
    assert records[1]["months"] == [] and records[1]["cpc"] is None


def test_a_month_with_no_figure_is_left_out_not_counted_as_zero():
    body = response([item("dog bed", [(2026, 1, 300), (2025, 12, None), (2025, 11, 100)])])
    (record,) = parse_items(["dog bed"], body)
    assert [v for _, v in record["months"]] == [100, 300]


def test_matching_ignores_the_case_the_api_uses_and_an_empty_or_failed_response_gives_empty_records():
    body = response([item("Dog Bed", [(2026, 1, 300)])])
    assert parse_items(["dog bed"], body)[0]["months"] == [[month_number(2026, 1), 300]]
    assert parse_items(["dog bed"], {"tasks": [{"status_code": 40501, "result": None}]})[0]["months"] == []
    assert parse_items(["dog bed"], {})[0]["months"] == []


def test_batches_of_at_most_700_keep_everything_in_order():
    words = [f"k{i}" for i in range(1501)]
    parts = batches(words)
    assert [len(p) for p in parts] == [700, 700, 101]
    assert [w for p in parts for w in p] == words
    assert batches([]) == []
