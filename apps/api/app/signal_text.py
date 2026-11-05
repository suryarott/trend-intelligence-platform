"""The words of a signal that say what it is ABOUT, which is what gets embedded.

A signal's `raw_text` is written for people to read: a platform label ("TikTok: ", "YouTube (channel): ") and, for the
search signals, a sentence around the keyword. Embedded as is, those frames dominate the vector: 1,200 Google Trends
sentences about unrelated products ("X is a rising search query related to Y (Google Trends, US) up N%") looked alike
to the model and formed one "trend" holding 73% of all signals. Measured 2026-10-11 on the production signals, using
the search term that found each signal as the topic: how well similarity told same-topic pairs from different-topic
pairs was 0.80 (1.0 is perfect, 0.5 is chance) on the text as written and 0.96 with the frame removed. Only the
embedding uses this text; `raw_text` and every name or alias shown to a person stay as written.
"""

from __future__ import annotations

import re

_LABEL = re.compile(r"^(?:TikTok|X post|Instagram post|Pinterest pin|Threads post|YouTube \([^)]*\)):\s*", re.IGNORECASE)
_RISING = re.compile(r'^"(?P<query>.+?)" is a rising search query related to "(?P<seed>.+?)"', re.DOTALL)
_INTEREST = re.compile(r'^Search interest in "(?P<keyword>.+?)" is at ')
_VOLUME = re.compile(r'^"(?P<keyword>.+?)" gets an estimated ')
# A competitor store's new product (apps/ingestion-engine store_catalog.new_product_signal): "New at allbirds.com: Tree Dasher 2, 135.00 USD".
_NEW_AT = re.compile(r'^New at [^\s:]+:\s*(?P<title>.+?)(?:,\s*[\d.,]+(?:\s*[A-Z]{3})?)?$', re.DOTALL)


def topic_text(raw_text: str) -> str:
    """The signal without its platform label and without the sentence frame around a search keyword.
    Anything that is not one of those shapes (a post, a pin, a headline) comes back as written, minus the label."""
    text = _LABEL.sub("", raw_text.strip())
    rising = _RISING.match(text)
    if rising:
        return f"{rising['query']}, {rising['seed']}"
    for frame in (_INTEREST, _VOLUME):
        match = frame.match(text)
        if match:
            return match["keyword"]
    new_at = _NEW_AT.match(text)
    if new_at:
        return new_at["title"]
    return text or raw_text
