"""Product-name -> search keyword, for the per-product DataForSEO refresh
(app/jobs/product_keyword_refresh.py). Deliberately dumb: lowercase +
whitespace-collapse, not NLP — the same [ASSUMPTION] status as
app/category_keywords.py's hand-picked lists, a starting heuristic to
calibrate with pilot data, not a claim that every product name makes a
good literal search query.
"""

import re


def keyword_for_product(name: str) -> str | None:
    normalized = re.sub(r"\s+", " ", name).strip().lower()
    return normalized or None
