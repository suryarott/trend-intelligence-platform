"""A product's search phrase: the 2-3 word product type that Google search history, the keyword file the product scraper
searches (Amazon, Flipkart, ...), the market-trend reading and Upside all look up.

The AI writes it into attributes["search_query"] (app/llm.py extract_attributes). A client editor can replace it on the
product page; attributes["search_query_by"] = "client" then marks it as theirs, so a later AI extraction (a catalog
re-upload) never overwrites it. The readers stay unchanged: they all read attributes["search_query"][0], else the name
(app/market_trend.py search_keyword, and keyword_for_product in the forecasting engine).
"""

from __future__ import annotations

from app.llm import clean_search_query

CLIENT = "client"
MAX_CLIENT_WORDS = 6  # the AI is held to 3; a client may name their exact product type ("recovery slide sandal for men")
MAX_CLIENT_CHARS = 80


def phrase_of(name: str, attributes: dict | None) -> str | None:
    """The phrase the collectors search: the stored one, else the product's name; lowercase, spaces collapsed."""
    phrases = (attributes or {}).get("search_query") or []
    raw = phrases[0] if phrases else name
    return " ".join(str(raw).lower().split()) or None


def check_client_phrase(raw: str | None) -> str:
    """A phrase typed by a client, cleaned like the AI's. Raises ValueError when nothing searchable is left or it is too long."""
    cleaned = clean_search_query(raw)
    if not cleaned:
        raise ValueError("search phrase must contain at least one letter or digit")
    phrase = cleaned[0]
    if len(phrase.split()) > MAX_CLIENT_WORDS or len(phrase) > MAX_CLIENT_CHARS:
        raise ValueError(f"search phrase must be at most {MAX_CLIENT_WORDS} words and {MAX_CLIENT_CHARS} characters")
    return phrase


def with_client_phrase(attributes: dict | None, phrase: str) -> dict:
    """The attributes with the client's phrase stored as the one the collectors search, marked as the client's."""
    return {**(attributes or {}), "search_query": [phrase], "search_query_by": CLIENT}


def keep_client_phrase(previous: dict | None, fresh: dict) -> dict:
    """Freshly extracted attributes, keeping a phrase the client set before (the AI's new phrase is dropped)."""
    if (previous or {}).get("search_query_by") != CLIENT:
        return fresh
    return {**fresh, "search_query": previous["search_query"], "search_query_by": CLIENT}
