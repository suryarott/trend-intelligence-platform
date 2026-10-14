"""Unrelated 'rising search' signals ("learn golang" under "protein powder") are kept out of trends.
The examples are the real ones from the 2026-10-03 screenshots."""

import uuid
from types import SimpleNamespace

import pytest

from app import query_relevance as qr

DASH = "—"


def rising(query, seed, growth):
    return f'"{query}" is a rising search query related to "{seed}" (Google Trends, US) {DASH} up {growth}% relative to the prior period.'


class FakeLLM:
    """Answers from a table; records what it was asked."""

    def __init__(self, unrelated=(), fail=False):
        self.unrelated, self.fail, self.asked = set(unrelated), fail, []

    async def classify(self, text, taxonomy, *, multi_label=True, max_labels=None):
        self.asked.append(text)
        if self.fail:
            raise RuntimeError("model down")
        label = "unrelated" if any(f'"{q}"' in text for q in self.unrelated) else "related"
        return SimpleNamespace(labels=[label], confidence=0.9)


def test_the_signal_text_is_parsed():
    assert qr.parse_rising_query(rising("learn golang", "protein powder", 91350)) == ("learn golang", "protein powder", 91350)
    assert qr.parse_rising_query(rising("a2 cricket bat", "cricket bat", 63850)) == ("a2 cricket bat", "cricket bat", 63850)
    assert qr.parse_rising_query('"running shoes" gets an estimated 301,000/mo searches on Google (US) via DataForSEO, up 60% vs. the prior period.') is None
    assert qr.parse_rising_query('Search interest in "skincare routine" is at 42/100 relative to its own trailing 7 days (Google Trends, US).') is None
    assert qr.parse_rising_query("") is None


@pytest.mark.parametrize("query,seed,expected", [
    ("gray nicolls cricket bat", "cricket bat", True),
    ("running sneakers", "running shoes", True),  # shared word
    ("shoe", "shoes", True),  # a plural is the same word
    ("learn golang", "protein powder", False),
    ("hoka clifton", "running shoes", False),
])
def test_shared_words(query, seed, expected):
    assert qr.shares_a_word(query, seed) is expected


@pytest.mark.parametrize("query,seed,growth", [
    ("learn golang", "protein powder", 91350),
    ("moving company quotes", "running shoes", 85700),
    ("python tutorial", "protein powder", 89050),
    ("iphone 16 review", "protein powder", 89300),
    ("tax software comparison", "running shoes", 93450),
])
async def test_breakout_noise_is_dropped_without_asking_a_model(query, seed, growth):
    llm = FakeLLM()
    assert await qr.is_unrelated(rising(query, seed, growth), llm) is True
    assert llm.asked == []  # the rule is enough; no model call, no cost


async def test_a_query_that_shares_a_word_is_kept_even_at_breakout_scale():
    llm = FakeLLM()
    assert await qr.is_unrelated(rising("kashmir willow cricket bat", "cricket bat", 250000), llm) is False
    assert llm.asked == []


async def test_smaller_unrelated_growth_is_judged_by_the_model():
    llm = FakeLLM(unrelated={"lohan", "concerts", "organic skincare products"})
    assert await qr.is_unrelated(rising("lohan", "skincare routine", 250), llm) is True
    assert await qr.is_unrelated(rising("concerts", "skincare routine", 1000), llm) is True
    assert await qr.is_unrelated(rising("organic skincare products", "running shoes", 400), llm) is True
    assert await qr.is_unrelated(rising("hoka clifton", "running shoes", 300), llm) is False  # a brand and model: kept
    assert len(llm.asked) == 4 and '"hoka clifton"' in llm.asked[-1] and '"running shoes"' in llm.asked[-1]


async def test_when_the_model_cannot_answer_the_signal_is_kept():
    assert await qr.is_unrelated(rising("lohan", "skincare routine", 250), FakeLLM(fail=True)) is False
    assert await qr.is_unrelated(rising("lohan", "skincare routine", 250), None) is False


async def test_anything_that_is_not_a_rising_search_is_left_alone():
    llm = FakeLLM()
    assert await qr.is_unrelated('Search interest in "skincare routine" is at 42/100 relative to its own trailing 7 days (Google Trends, US).', llm) is False
    assert await qr.is_unrelated("Reddit post about protein shakes", llm) is False
    assert llm.asked == []


# --- the rising searches a client is shown ---------------------------------------------------------------------------------------------
# Real ones from production (2026-10-13): Google lists them under a phrase because of one shared word.


@pytest.mark.parametrize("query,seed,expected", [
    ("what time is the super bowl 2026", "slow feeder dog bowl", False),  # only "bowl" is shared
    ("what time is the super bowl 2026", "Interactive Slow Feeder Dog Bowl", False),
    ("what does ssd stand for", "laptop stand", False),
    ("general motors oil cooler lawsuit", "cooler", False),  # one word proves nothing for a one-word phrase: the model judges it
    ("coolers", "cooler", True),  # only the phrase itself passes on words alone
    ("dog beds for large dogs", "dog bed", True),  # both words, a plural
    ("bed bath and beyond", "dog bed", False),
    ("kashmir willow cricket bat", "cricket bat", True),
    ("running sneakers", "running shoes", False),  # one of two: the model decides
    ("petzl headlamp", "headlamp", False),  # a brand: the model decides (and keeps it)
    ("best slow feeder bowl for dogs", "slow feeder dog bowl", True),
    ("the best of the best", "the best dog bed", False),  # filler words are not shared words
    ("dune 2026 release", "dune 2026", False),  # a year is not a word
    ("anything", "", True),  # nothing to compare with
])
def test_a_search_is_about_a_phrase_when_it_has_two_of_its_own_words(query, seed, expected):
    assert qr.about_enough(query, seed) is expected


def report_for(rising, keywords=("slow feeder dog bowl",), **extra):
    return {"keywords": list(keywords), "related_queries": {"top": [{"name": "dog bowl", "value": 100}], "rising": rising}, **extra}


def item(name, value=100):
    return {"name": name, "value": value}


async def test_only_the_searches_that_are_not_obviously_about_the_phrase_are_put_to_the_model_and_the_unrelated_ones_go():
    llm = FakeLLM(unrelated=["what time is the super bowl 2026", "green day super bowl"])
    report = report_for([
        item("slow feeder bowl for dogs", 40),  # two of its own words: kept without asking
        item("what time is the super bowl 2026", 15200),  # one shared word, the model says unrelated
        item("green day super bowl", 900),
        item("dog bowl stand", 50),  # dog + bowl: kept without asking
        item("outward hound brand", 70),  # no shared word, the model says related (a brand): kept
    ])
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], llm) is True
    assert [i["name"] for i in report["related_queries"]["rising"]] == ["slow feeder bowl for dogs", "dog bowl stand", "outward hound brand"]
    assert sorted(a.split('"')[1] for a in llm.asked) == ["green day super bowl", "outward hound brand", "what time is the super bowl 2026"]
    assert report["rising_checked"] is True and report["rising_dropped"] == 2
    assert report["related_queries"]["top"] == [{"name": "dog bowl", "value": 100}]  # the "top" list is not touched


async def test_a_report_is_judged_once():
    llm = FakeLLM(unrelated=["what time is the super bowl 2026"])
    report = report_for([item("what time is the super bowl 2026", 15200)])
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], llm) is True
    asked = len(llm.asked)
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], llm) is False
    assert len(llm.asked) == asked


async def test_a_search_the_model_cannot_judge_stays_and_the_report_is_asked_again_next_time():
    report = report_for([item("what time is the super bowl 2026", 15200)])
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], FakeLLM(fail=True)) is False  # nothing changed
    assert "rising_checked" not in report and len(report["related_queries"]["rising"]) == 1
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], None) is False  # no model at all: the same
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], FakeLLM(unrelated=["what time is the super bowl 2026"])) is True
    assert report["related_queries"]["rising"] == [] and report["rising_checked"] is True


async def test_what_could_be_judged_is_dropped_even_when_another_search_could_not():
    class OneFails(FakeLLM):
        async def classify(self, text, taxonomy, *, multi_label=True, max_labels=None):
            if '"mystery"' in text:
                raise RuntimeError("model down")
            return await super().classify(text, taxonomy, multi_label=multi_label, max_labels=max_labels)

    report = report_for([item("mystery"), item("what time is the super bowl 2026", 15200)])
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], OneFails(unrelated=["what time is the super bowl 2026"])) is True
    assert [i["name"] for i in report["related_queries"]["rising"]] == ["mystery"]
    assert "rising_checked" not in report and report["rising_dropped"] == 1  # the undecided one is asked again later
    assert await qr.clean_rising_queries(report, ["slow feeder dog bowl"], FakeLLM(unrelated=["mystery"])) is True  # the next look asks again
    assert report["related_queries"]["rising"] == [] and report["rising_checked"] is True and report["rising_dropped"] == 2  # both counted


async def test_a_comparison_of_several_phrases_and_a_report_with_no_lists_are_left_alone():
    llm = FakeLLM(unrelated=["what time is the super bowl 2026"])
    comparison = report_for([item("what time is the super bowl 2026")], keywords=("dog bowl", "cat bowl"))
    assert await qr.clean_rising_queries(comparison, ["dog bowl", "cat bowl"], llm) is False
    assert len(comparison["related_queries"]["rising"]) == 1 and llm.asked == []
    assert await qr.clean_rising_queries({"keywords": ["dog bowl"], "related_queries": None}, ["dog bowl"], llm) is False
    assert await qr.clean_rising_queries({"keywords": ["dog bowl"]}, ["dog bowl"], llm) is False


# --- a market idea the client already sells is not an addition ---------------------------------------------------------------------------
# Production 2026-10-13: the idea "Insulated water bottle" sat next to the client's own "Insulated Water Bottle" and counted as a "potential product to add".


@pytest.mark.parametrize("idea,sold,expected", [
    ("Insulated water bottle", ["Insulated Water Bottle"], True),  # the same product, only the capitals differ
    ("Resistance bands", ["Resistance Band Set", "Yoga Mat"], True),  # a plural and a longer name
    ("Hiking backpack", ["Hiking Backpack 40L Waterproof"], True),  # the idea is a part of the product's name
    ("Pickleball paddles", ["Badminton", "Cricket Bat"], False),  # a different product
    ("Cooler and picnic gear", ["Insulated Water Bottle"], False),  # shares no word
    ("Camping tent", ["Camping stove"], False),  # one of two words is not the idea
    ("Yoga mat", [], False),  # a client with nothing in the catalogue sells nothing
    ("", ["Yoga Mat"], False),  # nothing to compare
    ("the best", ["The Best Dog Bed"], False),  # filler words are not an idea
])
def test_an_idea_is_already_sold_when_all_its_words_are_in_a_product_name(idea, sold, expected):
    assert qr.already_sold(idea, sold) is expected
