"""Is a "rising search" signal about the product it was found under?

Google lists "rising related queries" for a search term, and for a low-volume term the list is full of
unrelated noise: "learn golang" under "protein powder" (up 91,350%), "moving company quotes" under
"running shoes", "concerts" under "skincare routine". Those became trends of their own (2026-10-03
screenshot) and filled the Trends Explorer with junk.

Signals look like:  "learn golang" is a rising search query related to "protein powder" (Google Trends, US)
                    <dash> up 91350% relative to the prior period.

Rules, cheapest first:
  1. The query shares a word with the product phrase (sneakers / "running sneakers"): related.
  2. No shared word and the growth is breakout scale (5000% and up, which on a tiny base is noise): unrelated.
  3. No shared word, smaller growth: could be a brand or model ("hoka clifton" under "running shoes") or
     noise ("lohan" under "skincare routine"), so a language model is asked once. If it cannot answer, the signal
     is kept: a wrong drop loses a real trend, a wrong keep only shows one more row.
"""

from __future__ import annotations

import asyncio
import logging
import re

logger = logging.getLogger(__name__)

BREAKOUT_VALUE = 5000  # same meaning as the collector's: Google's "Breakout" is more than 5000% growth

_RISING = re.compile(
    r'^"(?P<query>.+?)" is a rising search query related to "(?P<seed>.+?)" \(Google Trends[^)]*\)\s*\S*\s*up (?P<growth>\d+)%',
    re.DOTALL,
)
_ANSWERS = ["related", "unrelated"]


def parse_rising_query(text: str) -> tuple[str, str, int] | None:
    """(query, product phrase, growth %) for a rising-search signal, else None."""
    match = _RISING.match((text or "").strip())
    return (match["query"], match["seed"], int(match["growth"])) if match else None


def stem(word: str) -> str:
    """A plural 's' dropped ("shoe" and "shoes" are one word)."""
    return word[:-1] if word.endswith("s") and len(word) > 3 else word


def stemmed_words(text: str) -> set[str]:
    """The words of 3+ letters, each stemmed."""
    return {stem(w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3}


def shares_a_word(query: str, seed: str) -> bool:
    """Any word of 3+ letters in common, ignoring a plural ("shoe" and "shoes")."""
    return bool(stemmed_words(query) & stemmed_words(seed))


async def _model_says_unrelated(query: str, seed: str, llm) -> bool | None:
    """The model's answer, asked once: True unrelated, False related, None when it could not answer."""
    try:
        answer = await llm.classify(
            f'A shopper searched for "{query}". Would someone interested in "{seed}" products plausibly make that '
            "search: same product family, a brand or model of it, an accessory, or a closely connected need? "
            "Answer related or unrelated.",
            _ANSWERS,
            multi_label=False,
        )
    except Exception:  # noqa: BLE001 — no answer: the caller keeps the signal
        logger.warning("could not judge %r against %r; keeping it", query, seed)
        return None
    return answer.labels[:1] == ["unrelated"]


async def is_unrelated(text: str, llm=None) -> bool:
    """True when this is a rising-search signal whose query is not about its product. False for everything
    else, including any signal that is not a rising search at all and any question the model cannot answer."""
    parsed = parse_rising_query(text)
    if parsed is None:
        return False
    query, seed, growth = parsed
    if shares_a_word(query, seed):
        return False
    if growth >= BREAKOUT_VALUE:
        return True
    if llm is None:
        return False
    return await _model_says_unrelated(query, seed, llm) is True


# --- the rising searches a client is shown (Trends page) ---------------------------------------------------------------------------
# One shared word is not enough there: "what time is the super bowl 2026" was listed under "slow feeder dog bowl" because of "bowl",
# and "what does ssd stand for" under "laptop stand" because of "stand". So a search is shown without a question only when it has at
# least two of the phrase's own words (a one-word phrase is never proved by words alone); every other one is put to the model, which keeps a brand,
# a model or an accessory ("nike calm slides" under "recovery slides") and drops the rest. Measured 2026-10-13 on 668 real searches in
# production: meaning-similarity could not do this job, because brands and models score in the same 0.4-0.7 band as the junk.

_FILLER = frozenset({
    "for", "the", "and", "with", "from", "near", "how", "what", "when", "where", "who", "why", "which", "your", "you", "are", "was",
    "can", "does", "did", "has", "have", "not", "best", "top", "new", "cheap", "buy", "online", "review", "reviews", "vs",
})
_JUDGE_CONCURRENCY = 4  # model calls in flight at once, as in the catalog import


def _content_words(text: str) -> set[str]:
    """Words of 3+ letters, stemmed, without filler; numbers such as a year are not words."""
    return {stem(w) for w in re.findall(r"[a-z]+", text.lower()) if len(w) >= 3 and w not in _FILLER}


def about_enough(query: str, seed: str) -> bool:
    """The search has at least two of the phrase's own words. A one-word phrase ("cooler") can never prove it: only the phrase itself
    passes, anything else ("gm oil cooler lawsuit", "petzl headlamp") is for the model."""
    seed_words = _content_words(seed)
    if not seed_words:
        return True  # nothing to compare with
    words = _content_words(query)
    return len(words & seed_words) >= 2 or (len(seed_words) == 1 and words == seed_words)


def already_sold(idea: str, product_names: list[str]) -> bool:
    """True when the client already sells what a market idea names: every word of the idea is in one of their product names ("Insulated water
    bottle" in "Insulated Water Bottle", "Resistance bands" in "Resistance Band Set"). Such an idea is not something to add."""
    words = _content_words(idea)
    return bool(words) and any(words <= _content_words(name) for name in product_names)


async def clean_rising_queries(report: dict, keywords: list[str], llm) -> bool:
    """Takes out of `report["related_queries"]["rising"]` the searches that are not about the one phrase the report is for, and marks the
    report (`rising_checked`) so it is judged once; True when the report changed. A comparison of several phrases is left alone (its
    lists mix them). A search the model cannot judge stays, and then the report is not marked, so a later look asks again."""
    related = report.get("related_queries")
    if len(keywords) != 1 or not related or report.get("rising_checked"):
        return False
    rising = related.get("rising") or []
    seed = keywords[0]
    gate = asyncio.Semaphore(_JUDGE_CONCURRENCY)

    async def verdict(item: dict) -> bool | None:  # True keep, False drop, None kept for lack of an answer
        if about_enough(item.get("name") or "", seed):
            return True
        if llm is None:
            return None
        async with gate:
            unrelated = await _model_says_unrelated(item["name"], seed, llm)
        return None if unrelated is None else not unrelated

    verdicts = await asyncio.gather(*(verdict(item) for item in rising))
    kept = [item for item, v in zip(rising, verdicts) if v is not False]
    undecided = any(v is None for v in verdicts)
    dropped = len(rising) - len(kept)
    if undecided and not dropped:
        return False  # nothing changed, and it must be asked again later
    related["rising"] = kept
    report["rising_dropped"] = report.get("rising_dropped", 0) + dropped
    if not undecided:
        report["rising_checked"] = True
    return True
