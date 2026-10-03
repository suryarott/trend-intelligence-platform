"""A representative keyword set per category, for the weekly
category-popularity rollup (docs/FORECASTING_ENGINE_PLAN.md §3.3) and its
DataForSEO refresh.

Same status as apps/api's own CATEGORY_TAXONOMY (app/llm.py):
[ASSUMPTION] — a starting, hand-picked list, not something a Platform
Admin curated through a real screen. §6 of the plan doc names this
explicitly as an open item ("who owns curating the representative
keyword set per category... a Platform Admin task with no current
screen/process for it") — this module is the placeholder that item
replaces once Sprint 14 builds that screen, not the final answer.

Keys must match apps/api's CATEGORY_TAXONOMY exactly (this service has no
access to that Python list directly — see app/db.py's own "no coupling"
reasoning — so the values are hand-copied, not imported).
"""

CATEGORY_KEYWORDS: dict[str, list[str]] = {
    "apparel": ["women's clothing", "men's clothing", "t-shirts", "activewear"],
    "footwear": ["running shoes", "sneakers", "boots"],
    "fitness_wellness": ["yoga mat", "resistance bands", "home gym equipment", "protein powder"],
    "beauty_personal_care": ["skincare routine", "face serum", "moisturizer", "makeup"],
    "home": ["home decor", "candles", "throw blanket", "kitchen gadgets"],
    "food_beverage": ["meal prep", "coffee subscription", "snack box"],
    "accessories": ["handbags", "sunglasses", "jewelry"],
    "outdoor": ["camping gear", "hiking backpack", "outdoor jacket"],
    "tech_accessories": ["phone case", "wireless earbuds", "laptop sleeve", "bluetooth speaker"],
    "pet_supplies": ["dog bed", "cat toys", "pet grooming", "dog bowl"],
    "other": [],  # deliberately empty — a catch-all category has no representative search theme
}


def keywords_for_category(category: str | None) -> list[str]:
    if category is None:
        return []
    return CATEGORY_KEYWORDS.get(category, [])
