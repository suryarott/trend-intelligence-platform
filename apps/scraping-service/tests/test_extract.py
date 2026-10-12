"""Reading rows from a page with the caller's CSS selectors, keeping short values only."""

from scrapling import Selector

from app.config import settings
from app.extract import build_url, extract_rows

HTML = """<html><body><h1>Dog   beds</h1>
<div class="item"><a class="name" href="/p/1">Orthopedic dog bed</a><span class="price">$19.99</span><b class="tag">a</b><b class="tag">b</b></div>
<div class="item"><a class="name" href="/p/2">  Cooling   dog bed </a><span class="price">$24.50</span></div>
<div class="item"><a class="name" href="/p/3">   </a><span class="price"></span></div>
</body></html>"""
PAGE = Selector(HTML)
FIELDS = {"name": ("a.name::text", False), "price": (".price::text", False), "link": ("a.name::attr(href)", False)}


def test_the_keyword_is_url_encoded_into_the_template():
    assert build_url("https://s.example/search?q={keyword}&x=1", "dog bed & more") == "https://s.example/search?q=dog+bed+%26+more&x=1"
    assert build_url("https://s.example/{keyword}/{keyword}", "a/b") == "https://s.example/a%2Fb/a%2Fb"


def test_without_a_row_selector_the_page_is_one_row():
    assert extract_rows(PAGE, {"title": ("h1::text", False)}, None) == [{"title": "Dog beds"}]  # whitespace collapsed


def test_with_a_row_selector_each_element_is_a_row_and_the_fields_are_read_inside_it():
    rows = extract_rows(PAGE, FIELDS, ".item")
    assert rows == [
        {"name": "Orthopedic dog bed", "price": "$19.99", "link": "/p/1"},
        {"name": "Cooling dog bed", "price": "$24.50", "link": "/p/2"},
        {"name": None, "price": None, "link": "/p/3"},  # only the link is there: kept
    ]


def test_a_row_with_nothing_in_it_is_dropped_and_a_missing_field_is_none():
    rows = extract_rows(PAGE, {"name": ("a.name::text", False), "ghost": (".nope::text", False)}, ".item")
    assert [r["name"] for r in rows] == ["Orthopedic dog bed", "Cooling dog bed"]  # the blank third item has no value at all
    assert all(r["ghost"] is None for r in rows)


def test_all_returns_every_match_as_a_list_without_blanks():
    rows = extract_rows(PAGE, {"tags": (".tag::text", True), "prices": (".price::text", True)}, None)
    assert rows == [{"tags": ["a", "b"], "prices": ["$19.99", "$24.50"]}]


def test_a_page_with_no_match_gives_no_rows():
    assert extract_rows(PAGE, FIELDS, ".nothing") == [] and extract_rows(Selector("<html></html>"), FIELDS, None) == []


def test_a_value_is_cut_to_a_short_snippet(monkeypatch):
    monkeypatch.setattr(settings, "max_value_chars", 10)
    page = Selector("<html><body><p>" + "word " * 100 + "</p></body></html>")
    (row,) = extract_rows(page, {"text": ("p::text", False)}, None)
    assert row["text"] == "word word " [:10] and len(row["text"]) == 10


def test_the_number_of_rows_is_capped_by_the_job_and_by_the_service(monkeypatch):
    page = Selector("<html><body>" + "".join(f"<i class='r'>{n}</i>" for n in range(30)) + "</body></html>")
    fields = {"n": ("i::text", False)}
    assert len(extract_rows(page, fields, ".r", max_rows=5)) == 5
    monkeypatch.setattr(settings, "max_rows_per_page", 8)
    assert len(extract_rows(page, fields, ".r", max_rows=500)) == 8 and len(extract_rows(page, fields, ".r")) == 8


def test_a_list_keeps_at_most_fifty_values_and_leaves_out_blank_ones():
    page = Selector("<html><body>" + "".join(f"<b class='t'>v{n}</b>" for n in range(60)) + "<a class='name'>  </a><a class='name'>real</a></body></html>")
    (row,) = extract_rows(page, {"tags": (".t::text", True), "names": ("a.name::text", True)}, None)
    assert len(row["tags"]) == 50 and row["tags"][0] == "v0" and row["names"] == ["real"]
