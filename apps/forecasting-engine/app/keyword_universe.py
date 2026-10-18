"""Keyword list for the search-demand growth model (docs/DATAFORSEO_TRAINING_DATA_PLAN.md step 2).

Pure pieces only: seeds, the request DataForSEO gets, the filters, and the spend cap. The
runner that makes the paid calls is scripts/build_keyword_universe.py.

Deliberate differences from the plan, each from the 2026-10-08 probe:
- `keyword_suggestions` only. `keyword_ideas` for "dog bed" returned "dog" (2.7M searches) first:
  it drifts off the seed. Every suggestion contains the seed words, so the category is the
  seed's category and no embedding classifier is needed.
- The commercial/transactional filter runs on DataForSEO's side, so rows we would throw away are
  never paid for (rows are what is billed).
- Client product names and detected trend names are not seeds: both live behind tenant RLS or
  in the trend corpus, and the first model needs neither.
"""

from __future__ import annotations

import re

from app.category_keywords import CATEGORY_KEYWORDS
from app.config import MARKET

# Seeds per category: the hand-picked set the weekly rollup already uses, plus three or four
# more product nouns each, so one seed cannot dominate a category.
EXTRA_SEEDS: dict[str, list[str]] = {
    "apparel": ["hoodies", "jeans", "dresses"],
    "footwear": ["sandals", "walking shoes", "hiking boots", "slippers"],
    "fitness_wellness": ["dumbbells", "foam roller", "kettlebell"],
    "beauty_personal_care": ["sunscreen", "shampoo", "lipstick"],
    "home": ["air fryer", "bedding sets", "storage baskets"],
    "food_beverage": ["protein bars", "tea", "hot sauce", "olive oil"],
    "accessories": ["watches", "wallets", "backpacks", "scarves"],
    "outdoor": ["tent", "sleeping bag", "water bottle", "camping chair"],
    "tech_accessories": ["phone charger", "usb c cable", "screen protector"],
    "pet_supplies": ["dog leash", "cat litter", "dog harness"],
}
SEEDS: dict[str, list[str]] = {c: [*kws, *EXTRA_SEEDS.get(c, [])] for c, kws in CATEGORY_KEYWORDS.items() if kws}

# (lowest monthly searches, highest exclusive or None, rows to ask for). Three bands per seed so
# the small keywords, where the interesting growth starts, are not crowded out by the big ones.
BANDS: list[tuple[int, int | None, int]] = [(1000, None, 250), (300, 1000, 250), (100, 300, 250)]
MIN_VOLUME = 100
INTENTS = ["commercial", "transactional"]
LOCATION_CODE = MARKET.location_code
LANGUAGE_CODE = "en"

# DataForSEO's price for these Labs endpoints: per task, then per row returned.
COST_PER_CALL = 0.012
COST_PER_ROW = 0.00012

# Things a shop cannot sell: places, jobs, classes, repairs, and sites people want to open.
_SKIP = re.compile(
    r"\b(near me|nearby|near|open now|jobs?|careers?|hiring|salary|classes|class|courses?|lessons?|"
    r"repairs?|services|customer service|rentals?|rent|wiki|wikipedia|reddit|youtube|tiktok|facebook|instagram|pinterest|"
    r"login|pdf|porn|xxx|nude|escort|onlyfans)\b"
)


def request_body(seed: str, low: int, high: int | None, rows: int) -> dict:
    """The keyword_suggestions body for one (seed, volume band)."""
    conditions: list = [["keyword_info.search_volume", ">=", low]]
    if high is not None:
        conditions += ["and", ["keyword_info.search_volume", "<", high]]
    conditions += ["and", ["search_intent_info.main_intent", "in", INTENTS]]
    return {
        "keyword": seed, "location_code": LOCATION_CODE, "language_code": LANGUAGE_CODE, "include_seed_keyword": True,
        "limit": rows, "order_by": ["keyword_info.search_volume,desc"], "filters": conditions,
    }


def estimate(rows: int) -> float:
    return COST_PER_CALL + COST_PER_ROW * rows


def keep(item: dict) -> dict | None:
    """One suggestion row -> the fields we keep, or None when it is not something to sell."""
    word = (item.get("keyword") or "").strip().lower()
    info = item.get("keyword_info") or {}
    volume = info.get("search_volume") or 0
    intent = (item.get("search_intent_info") or {}).get("main_intent")
    if not word or volume < MIN_VOLUME or intent not in INTENTS or _SKIP.search(word):
        return None
    if (item.get("keyword_properties") or {}).get("is_another_language"):
        return None
    return {"keyword": word, "volume": int(volume), "cpc": info.get("cpc"), "competition": info.get("competition"), "intent": intent}


def merge(universe: dict[str, dict], category: str, seed: str, rows: list[dict]) -> int:
    """Adds kept rows to `universe` (keyword -> row) and returns how many were new. A keyword
    found under seeds of two categories gets `categories` of size 2 and is dropped at the end by
    `unambiguous`: its category label would be a guess."""
    new = 0
    for row in rows:
        known = universe.get(row["keyword"])
        if known is None:
            universe[row["keyword"]] = {**row, "category": category, "seed": seed, "categories": [category]}
            new += 1
        elif category not in known["categories"]:
            known["categories"].append(category)
    return new


def unambiguous(universe: dict[str, dict]) -> list[dict]:
    return sorted((r for r in universe.values() if len(r["categories"]) == 1), key=lambda r: (r["category"], r["keyword"]))


class Spend:
    """Running DataForSEO spend with a hard cap, from each response's own `cost`."""

    def __init__(self, cap: float) -> None:
        self.cap, self.spent = cap, 0.0

    def allows(self, rows: int) -> bool:
        return self.spent + estimate(rows) <= self.cap

    def add(self, cost: float) -> None:
        self.spent += cost
