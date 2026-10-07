"""The search phrase stored on a product (app/llm.py clean_search_query) and the broader phrases it may be read through
(app/phrases.py): the first production upload had phrases nobody searches for ("braided usbc cable": 0 searches a month)."""

import pytest

from app.llm import clean_search_query
from app.phrases import broader_phrases


@pytest.mark.parametrize("raw,expected", [
    ("Braided USB-C Cable", ["braided usb c cable"]),
    ("braided usbc cable", ["braided usb c cable"]),  # nobody searches the joined form
    ("  Pour-Over   Coffee Dripper! ", ["pour over coffee dripper"]),
    ("dog bed", ["dog bed"]),
    ("", []), (None, []), ("   ", []), ("!!!", []),
    ("Büro-Stuhl ergonomisch", ["büro stuhl ergonomisch"]),  # a letter of any language is a letter (it became "b ro stuhl")
    ("办公椅", ["办公椅"]), ("Fauteuil de bureau_noir", ["fauteuil de bureau noir"]),
])
def test_the_phrase_is_stored_the_way_people_search_it(raw, expected):
    assert clean_search_query(raw) == expected


def test_broader_phrases_drop_the_leading_words_down_to_two():
    assert broader_phrases("foldable aluminum laptop stand") == ["aluminum laptop stand", "laptop stand"]
    assert broader_phrases("orthopedic dog bed") == ["dog bed"]
    assert broader_phrases("dog bed") == [] and broader_phrases("yoga") == []
    assert broader_phrases("sleeping bag and pad") == []  # names two things: its tail is not a smaller version of it


def test_a_hashtag_keeps_letters_of_any_language():
    from app.insights import hashtag_for

    assert hashtag_for("Büro Stuhl") == "bürostuhl" and hashtag_for("办公椅") == "办公椅"
    assert hashtag_for("dog bed") == "dogbed" and hashtag_for("usb-c cable (6ft)") == "usbccable6ft"
    assert hashtag_for("ab") is None and hashtag_for("!!!") is None and hashtag_for("x" * 41) is None
