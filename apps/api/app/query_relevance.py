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
    try:
        answer = await llm.classify(
            f'A shopper searched for "{query}". Would someone interested in "{seed}" products plausibly make that '
            "search: same product family, a brand or model of it, an accessory, or a closely connected need? "
            "Answer related or unrelated.",
            _ANSWERS,
            multi_label=False,
        )
    except Exception:  # noqa: BLE001 — no answer: keep the signal
        logger.warning("could not judge %r against %r; keeping it", query, seed)
        return False
    return answer.labels[:1] == ["unrelated"]
