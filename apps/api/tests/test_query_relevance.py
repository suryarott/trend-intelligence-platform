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
