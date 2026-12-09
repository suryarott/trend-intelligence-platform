"""Versioned, per-category query sets — what the social collectors search
for. Replaces six hard-coded generic keywords as the only thing any social
collector ever looked for (the project review's "category-blind seeds").

Which sets are active is config (INGESTION_QUERY_CATEGORIES, CSV of keys
below); the default is `generic` — exactly the old seeds — so nothing
changes until pilot categories are chosen. Keys match apps/api's
CATEGORY_TAXONOMY (app/llm.py).

Every signal a collector stores is stamped with QUERY_SET_VERSION and the
query that found it (migration 0037), so a result can be traced back to
the exact set that produced it. Change the version whenever any set's
contents change.

Subreddits are real, public, SFW communities. Keywords are plain shopper
phrasing; hashtags are derived from them (letters and digits only, as_hashtag), the same way
apify_social.py always derived Instagram hashtags. Review and extend these
with the pilot's design partners before relying on any one category.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.config import settings

QUERY_SET_VERSION = "2026-10-28.1"  # India version 1 sets added


@dataclass(frozen=True)
class QuerySet:
    keywords: tuple[str, ...]
    subreddits: tuple[str, ...]


QUERY_SETS: dict[str, QuerySet] = {
    # The pre-2026-09-27 seeds, unchanged (keyword_planner.SEED_KEYWORDS,
    # reddit.SEED_SUBREDDITS).
    "generic": QuerySet(
        keywords=("running shoes", "recovery sandals", "skincare routine", "protein powder", "hiking gear", "wireless earbuds"),
        subreddits=("streetwear", "sneakers", "Fitness", "SkincareAddiction", "BuyItForLife", "CampingGear", "gadgets"),
    ),
    "apparel": QuerySet(
        keywords=("streetwear outfit", "capsule wardrobe", "athleisure", "linen pants", "oversized hoodie", "workwear jacket"),
        subreddits=("streetwear", "femalefashionadvice", "malefashionadvice"),
    ),
    "footwear": QuerySet(
        keywords=("running shoes", "recovery sandals", "trail running shoes", "retro sneakers", "barefoot shoes", "platform sneakers"),
        subreddits=("Sneakers", "RunningShoeGeeks", "goodyearwelt"),
    ),
    "fitness_wellness": QuerySet(
        keywords=("protein powder", "creatine", "pilates at home", "walking pad", "recovery tools", "electrolyte drink"),
        subreddits=("Fitness", "running", "xxfitness", "Supplements"),
    ),
    "beauty_personal_care": QuerySet(
        keywords=("skincare routine", "sunscreen", "retinol serum", "lip oil", "hair oil", "korean skincare"),
        subreddits=("SkincareAddiction", "MakeupAddiction", "AsianBeauty", "HaircareScience"),
    ),
    "home": QuerySet(
        keywords=("home decor", "cozy bedroom", "storage organization", "linen bedding", "air purifier", "desk setup"),
        subreddits=("HomeDecorating", "CozyPlaces", "malelivingspace", "BuyItForLife"),
    ),
    "food_beverage": QuerySet(
        keywords=("matcha", "cold brew", "high protein snacks", "hot sauce", "sourdough", "mocktails"),
        subreddits=("Cooking", "Coffee", "EatCheapAndHealthy", "tea"),
    ),
    "accessories": QuerySet(
        keywords=("crossbody bag", "minimalist watch", "gold jewelry", "tote bag", "sunglasses", "claw clip"),
        subreddits=("Watches", "handbags", "jewelry"),
    ),
    "outdoor": QuerySet(
        keywords=("hiking gear", "camping gear", "ultralight backpack", "trail running vest", "water bottle", "rain jacket"),
        subreddits=("CampingGear", "Ultralight", "hiking", "CampingandHiking"),
    ),
    "tech_accessories": QuerySet(
        keywords=("wireless earbuds", "phone case", "mechanical keyboard", "portable charger", "smart ring", "desk gadgets"),
        subreddits=("gadgets", "headphones", "MechanicalKeyboards"),
    ),
    "pet_supplies": QuerySet(
        keywords=("dog bed", "slow feeder dog bowl", "cat toys", "pet grooming brush", "dog harness", "automatic pet feeder"),
        subreddits=("dogs", "cats", "dogtraining", "CatAdvice"),
    ),
}


# India version 1 (owner, 2026-10-27): the owner's India categories, in the phrases Indian shoppers type. No subreddits: Reddit is skipped in India.
QUERY_SETS.update({
    "india_generic": QuerySet(
        keywords=("kurti for women", "saree", "oversized t shirt men", "home decor items", "face serum", "lipstick combo"), subreddits=()),
    "india_ethnic_wear": QuerySet(
        keywords=("kurti for women", "cotton kurti", "anarkali kurta", "saree", "banarasi saree", "lehenga choli", "kurta set for women",
                  "kurta for men"), subreddits=()),
    "india_mens_tshirts": QuerySet(keywords=("oversized t shirt men", "polo t shirt men", "printed t shirt men", "cotton t shirt men"), subreddits=()),
    "india_home_decor": QuerySet(
        keywords=("home decor items", "wall decor", "diwali decoration items", "fairy lights", "bedsheet double bed", "curtains", "pooja items"),
        subreddits=()),
    "india_beauty": QuerySet(
        keywords=("face serum", "sunscreen spf 50", "lipstick combo", "kajal", "onion hair oil", "face wash", "makeup kit"), subreddits=()),
})

# Onboarding industries (apps/api app/market_ideas.py INDUSTRIES) -> the query sets that cover them. Industries with no set of their own
# (toys, baby, automotive, office, travel, tools, crafts) still reach the collectors through their market ideas (collector_seed_keywords).
INDUSTRY_SETS: dict[str, tuple[str, ...]] = {
    "Fitness & Gym Equipment": ("fitness_wellness",),
    "Health & Nutritional Supplements": ("fitness_wellness",),
    "Outdoor & Sporting Equipment": ("outdoor",),
    "Apparel & Footwear": ("apparel", "footwear"),
    "Consumer Electronics": ("tech_accessories",),
    "Home Goods & Furniture": ("home",),
    "Beauty & Personal Care": ("beauty_personal_care",),
    "Pet Supplies": ("pet_supplies",),
    "Food & Beverage": ("food_beverage",),
    "Jewelry & Accessories": ("accessories",),
}
# On an India server the owner's India categories map to the India sets; other industries reach the collectors through their market ideas.
INDIA_INDUSTRY_SETS: dict[str, tuple[str, ...]] = {
    "Apparel & Footwear": ("india_ethnic_wear", "india_mens_tshirts"),
    "Home Goods & Furniture": ("india_home_decor",),
    "Beauty & Personal Care": ("india_beauty",),
}
_industry_keys: list[str] = []  # refreshed from the clients' chosen industries at the start of each run (app/client_keywords.py)


def set_chosen_industries(industries) -> None:
    global _industry_keys
    sets = INDIA_INDUSTRY_SETS if settings.market == "IN" else INDUSTRY_SETS
    _industry_keys = _dedupe(k for i in sorted(industries) for k in sets.get(i, ()))


def _active() -> list[QuerySet]:
    """INGESTION_QUERY_CATEGORIES (default generic), then the sets of the industries some client chose."""
    keys = [k.strip() for k in settings.ingestion_query_categories.split(",") if k.strip()] or ["generic"]
    if settings.market == "IN" and keys == ["generic"]:
        keys = ["india_generic"]  # an India server left on the default must not search US phrases
    unknown = [k for k in keys if k not in QUERY_SETS]
    if unknown:
        raise RuntimeError(f"Unknown INGESTION_QUERY_CATEGORIES {unknown} — valid: {sorted(QUERY_SETS)}")
    return [QUERY_SETS[k] for k in _dedupe([*keys, *_industry_keys])]


def _dedupe(values) -> list[str]:
    seen, out = set(), []
    for v in values:
        if v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


# What the clients sell, refreshed from the database at the start of each collector run
# (app/client_keywords.py). Searched BEFORE the fixed query sets: "cricket bat" in a
# client's catalogue is worth more than another generic hiking keyword.
_client_keywords: list[str] = []
_market_keywords: list[str] = []  # phrases of the Best Sellers chart products (market_product_phrases): counted, not searched


def set_client_keywords(keywords: list[str]) -> None:
    global _client_keywords
    _client_keywords = _dedupe(keywords)


def client_keywords() -> list[str]:
    return list(_client_keywords)


def set_market_keywords(keywords: list[str]) -> None:
    global _market_keywords
    _market_keywords = _dedupe(keywords)


def counter_keywords() -> list[str]:
    """What the hashtag counters count: the clients' keywords, then the chart products' phrases, then the fixed query sets."""
    return _dedupe([*_client_keywords, *_market_keywords, *(k for qs in _active() for k in qs.keywords)])


def active_keywords() -> list[str]:
    return _dedupe([*_client_keywords, *(k for qs in _active() for k in qs.keywords)])


def social_keywords() -> list[str]:
    """What the paid social pull (Apify) searches. By default only what the clients sell: the fixed category lists are
    for the cheap Google sources, and a prepaid Apify credit should not be spent on generic keywords no client asked
    about (APIFY_CLIENT_KEYWORDS_ONLY=false restores the old behaviour)."""
    return client_keywords() if settings.apify_client_keywords_only else active_keywords()


def as_hashtag(keyword: str) -> str:
    """"co-ord set" -> "coordset": letters (any language) and digits only. Apify refuses a tag with "-", "&", "'" and the like."""
    return re.sub(r"[\W_]+", "", keyword.lower())


def social_hashtags() -> list[str]:
    return _dedupe(t for k in social_keywords() if (t := as_hashtag(k)))


def active_subreddits() -> list[str]:
    return _dedupe(s for qs in _active() for s in qs.subreddits)


def active_hashtags() -> list[str]:
    return _dedupe(t for k in active_keywords() if (t := as_hashtag(k)))
