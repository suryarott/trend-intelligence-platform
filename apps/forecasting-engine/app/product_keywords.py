"""Product -> search keyword, for the per-product DataForSEO refresh
(app/jobs/product_keyword_refresh.py) and the Google Trends market-trend refresh
(app/jobs/market_trend_refresh.py). Deliberately dumb: lowercase +
whitespace-collapse, not NLP — the same [ASSUMPTION] status as
app/category_keywords.py's hand-picked lists, a starting heuristic to
calibrate with pilot data, not a claim that every product name makes a
good literal search query.

A product's short search phrase (attributes["search_query"], extracted by apps/api
when the product is imported) is preferred over its name when given: a name like
"Nylon USB-C Cable (6ft)" has no Google search volume, "usb c cable" does. Must
stay in step with search_keyword() in apps/api/app/market_trend.py.
"""

import re


def keyword_for_product(name: str, attributes: dict | None = None) -> str | None:
    phrases = (attributes or {}).get("search_query") or []
    normalized = re.sub(r"\s+", " ", str(phrases[0] if phrases else name)).strip().lower()
    return normalized or None
