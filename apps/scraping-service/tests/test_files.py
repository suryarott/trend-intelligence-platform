"""Bulk files: .txt, .csv, .json and .jsonl lists of keywords and addresses."""

import json

import pytest

from app.files import BadFile, parse_upload


def parse(name, text, limit=100):
    return parse_upload(name, text.encode() if isinstance(text, str) else text, limit)


def test_a_text_file_has_one_value_per_line_and_urls_are_told_from_keywords():
    p = parse("k.txt", "dog bed\n\n# a comment\n  yoga   mat  \nhttps://site.example/p/1\nDOG BED\nhttp://site.example/p/2\n")
    assert p.keywords == ["dog bed", "yoga mat"]  # trimmed, whitespace collapsed, the repeat in other case dropped
    assert p.urls == ["https://site.example/p/1", "http://site.example/p/2"]
    assert p.skipped == 1


def test_a_csv_with_a_keyword_column_reads_that_column_whatever_its_position_or_case():
    p = parse("k.csv", "id,Keyword,notes\n1,dog bed,x\n2,cat toy,y\n3,,z\n")
    assert p.keywords == ["dog bed", "cat toy"] and p.skipped == 1


def test_a_csv_can_carry_keywords_and_addresses_in_two_columns():
    p = parse("k.csv", "keyword,url\ndog bed,https://site.example/a\n,https://site.example/b\n")
    assert p.keywords == ["dog bed"] and p.urls == ["https://site.example/a", "https://site.example/b"]


def test_a_csv_without_a_known_header_is_read_from_its_first_column_including_the_first_row():
    p = parse("k.csv", "dog bed,1\ncat toy,2\n")
    assert p.keywords == ["dog bed", "cat toy"]


def test_a_byte_order_mark_from_a_spreadsheet_export_is_ignored():
    p = parse("k.csv", b"\xef\xbb\xbfkeyword\ndog bed\n")
    assert p.keywords == ["dog bed"]


def test_json_may_be_a_list_of_strings_a_list_of_objects_or_a_keywords_and_urls_object():
    assert parse("k.json", json.dumps(["dog bed", "https://x.example/a"])).keywords == ["dog bed"]
    assert parse("k.json", json.dumps([{"keyword": "dog bed"}, {"url": "https://x.example/a"}, {"other": 1}])).urls == ["https://x.example/a"]
    p = parse("k.json", json.dumps({"keywords": ["a", "b"], "urls": ["https://x.example/a"]}))
    assert (p.keywords, p.urls) == (["a", "b"], ["https://x.example/a"])


def test_jsonl_has_one_value_per_line():
    p = parse("k.jsonl", '"dog bed"\n{"keyword": "cat toy"}\n\n{"url": "https://x.example/a"}\n')
    assert (p.keywords, p.urls) == (["dog bed", "cat toy"], ["https://x.example/a"])


def test_values_that_are_too_long_are_skipped_not_fatal():
    p = parse("k.txt", "ok\n" + "x" * 201 + "\nhttps://x.example/" + "a" * 2000 + "\n")
    assert p.keywords == ["ok"] and p.urls == [] and p.skipped == 2


@pytest.mark.parametrize("name, content, message", [
    ("k.xlsx", "a", "upload a .txt"),
    ("k.txt", b"\xff\xfe\x00bad", "not UTF-8"),
    ("k.json", "{not json", "not valid JSON"),
    ("k.json", '"just a string"', "must be a list"),
    ("k.jsonl", '"ok"\n{bad', "line 2 is not JSON"),
    ("k.txt", "# only a comment\n\n", "no keywords or addresses"),
    ("k.csv", "keyword\n,\n", "no keywords or addresses"),
])
def test_a_file_that_cannot_be_used_is_refused_with_a_reason(name, content, message):
    with pytest.raises(BadFile, match=message):
        parse(name, content)


def test_more_values_than_the_limit_refuses_the_file():
    with pytest.raises(BadFile, match="more than 3 values"):
        parse("k.txt", "a\nb\nc\nd\n", limit=3)
    assert parse("k.txt", "a\nb\nc\n", limit=3).keywords == ["a", "b", "c"]
