"""Buying intent and brand-launch language in a signal, by rules instead of a model call (docs/AI_DEPENDENCY_PLAN.md items 1-2).

Until 2026-11-20 both were asked of the model, one call per signal: about 3,000 of the 4,000 calls both markets made on 2026-11-18.
The answers were mostly noise. In 14 days the brand-launch check said yes 5 times out of ~9,200 signals. The buying-intent check
called 88% of India's Amazon best-seller listings "informational", though a product listed for sale is buying intent by definition.

Buying intent, in this order:
  1. a product listing (marketplace search results, Best Sellers charts, store feeds): yes;
  2. a search phrase or a post: yes when it carries the words people use when buying (price, buy, deal, review, "DM to order",
     a currency amount, and India's own: "price in india", sasta, kharid...), otherwise no.
Brand launch: launch language (launches, introducing, unveiled, new collection, pre-order, coming soon...) or a competitor
store's "New at <store>:" signal.
"""

from __future__ import annotations

import re

from app.signal_text import topic_text

# Signals that are a product offered for sale: the product scraper's marketplace searches and charts, the store feeds.
_LISTING_SOURCES = ("scrape_search", "scrape_amazon_charts", "scrape_generic_product", "firecrawl_store", "flipkart", "amazon", "scrape_flipkart")

_BUYING = re.compile(
    r"\b(buy|buying|bought|price[sd]?|pricing|cost|cheap|cheapest|affordable|budget|deals?|discount(?:ed|s)?|coupons?|promo|"
    r"offers?|sale|clearance|shop|shopping|order (?:now|online)|to order|preorder|review(?:s|ed)?|unboxing|haul|vs|versus|best|top \d+|"
    r"compare|comparison|worth it|under \d+|for sale|in stock|available|wholesale|free shipping|gifts?|gifting|"
    r"kharid\w*|kharee\w*|sasta|sasti|saste|kimat|keemat)\b"
    r"|[$₹€£]\s?\d|\bRs\.?\s?\d|\bdm (?:to|for) (?:order|price)|#ad\b"  # #ad: a sponsored post
    r"|सस्ता|सस्ते|सस्ती"  # सस्ता / सस्ते / सस्ती (cheap)
    r"|कीमत|खरीद",  # कीमत (price), खरीद (buy)
    re.IGNORECASE,
)

_LAUNCH = re.compile(
    r"\b(launch(?:es|ed|ing)?|introduc(?:es|ed|ing)|unveil(?:s|ed|ing)?|debut(?:s|ed)?|now available|just (?:dropped|launched|arrived)|"
    r"new (?:collection|arrivals?|release|drop|launch)|pre-?orders?|coming soon|limited edition|announc(?:es|ed|ing)|first look|"
    r"releas(?:es|ed|ing) (?:its|their|the|a) new)\b",
    re.IGNORECASE,
)
_NEW_AT_STORE = re.compile(r"^New at [^\s:]+:")


def purchase_intent(source: str | None, raw_text: str | None) -> bool:
    if (source or "").startswith(_LISTING_SOURCES):
        return True
    text = raw_text or ""
    return bool(_BUYING.search(topic_text(text) if text else ""))


def brand_launch(raw_text: str | None) -> bool:
    text = (raw_text or "").strip()
    return bool(_NEW_AT_STORE.match(text) or _LAUNCH.search(text))
