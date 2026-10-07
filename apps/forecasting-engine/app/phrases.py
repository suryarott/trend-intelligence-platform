"""A client's search phrase and the broader phrases it may be read through.

The phrase an AI writes for a product is sometimes more specific than anyone searches or tags ("foldable aluminum laptop
stand"): Google, the volume lookup and the hashtag counters then have nothing for it. The broader phrases drop the leading
words, keeping the end, which in English is what the thing is: "foldable aluminum laptop stand" -> "aluminum laptop stand",
"laptop stand". Down to two words, none for a phrase naming two things.

Kept in step with apps/forecasting-engine/app/phrases.py and apps/api/app/phrases.py (separate services, no shared code).
"""

from __future__ import annotations

_CONNECTORS = {"and", "or", "with", "for", "of", "in", "&", "+"}


def broader_phrases(keyword: str) -> list[str]:
    words = keyword.split()
    if _CONNECTORS & set(words):
        return []
    return [" ".join(words[i:]) for i in range(1, len(words) - 1)]
