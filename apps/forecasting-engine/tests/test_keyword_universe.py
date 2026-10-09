"""app/keyword_universe.py: what is asked for, what is kept, how categories are decided, and the spend cap."""

from app.category_keywords import CATEGORY_KEYWORDS
from app.keyword_universe import BANDS, SEEDS, Spend, estimate, keep, merge, request_body, unambiguous


def item(word="dog bed", volume=500, intent="transactional", **extra):
    return {"keyword": word, "keyword_info": {"search_volume": volume, "cpc": 0.4, "competition": 0.2},
            "search_intent_info": {"main_intent": intent}, **extra}


def test_every_category_with_a_keyword_set_has_seeds_and_the_original_ones_come_first():
    assert set(SEEDS) == {c for c, kws in CATEGORY_KEYWORDS.items() if kws}  # "other" has none on purpose
    for category, seeds in SEEDS.items():
        assert seeds[: len(CATEGORY_KEYWORDS[category])] == CATEGORY_KEYWORDS[category]
        assert len(seeds) == len(set(seeds)) >= 6


def test_the_request_asks_for_one_volume_band_of_shopping_intent_biggest_first():
    body = request_body("dog bed", 300, 1000, 250)
    assert body["keyword"] == "dog bed" and body["limit"] == 250 and body["location_code"] == 2840
    assert body["order_by"] == ["keyword_info.search_volume,desc"]
    assert body["filters"] == [
        ["keyword_info.search_volume", ">=", 300], "and", ["keyword_info.search_volume", "<", 1000], "and",
        ["search_intent_info.main_intent", "in", ["commercial", "transactional"]],
    ]
    top = request_body("dog bed", 1000, None, 250)["filters"]  # no upper bound in the top band
    assert top == [["keyword_info.search_volume", ">=", 1000], "and", ["search_intent_info.main_intent", "in", ["commercial", "transactional"]]]


def test_the_bands_cover_the_volume_range_without_gaps_or_overlap():
    ordered = sorted(BANDS)
    assert ordered[0][0] == 100 and ordered[-1][1] is None
    for (_, high, _), (low, _, _) in zip(ordered, ordered[1:]):
        assert high == low


def test_keeps_the_fields_the_model_needs_and_lowercases():
    assert keep(item("Dog Bed Large")) == {"keyword": "dog bed large", "volume": 500, "cpc": 0.4, "competition": 0.2, "intent": "transactional"}


def test_drops_what_a_shop_cannot_sell():
    assert keep(item("dog groomer near me")) is None
    assert keep(item("dog training classes")) is None
    assert keep(item("dog bed jobs")) is None
    assert keep(item("dog bed reddit")) is None
    assert keep(item("dog grooming services")) is None
    assert keep(item("dog bed", volume=99)) is None  # under the floor
    assert keep(item("dog bed", volume=100))["volume"] == 100  # the floor itself is kept
    assert keep(item("dog bed", intent="informational")) is None
    assert keep(item("dog bed", intent="navigational")) is None
    assert keep(item("dog bed", intent=None)) is None
    assert keep(item("perro cama", keyword_properties={"is_another_language": True})) is None
    assert keep({"keyword": "", "keyword_info": {"search_volume": 900}, "search_intent_info": {"main_intent": "commercial"}}) is None
    assert keep({"keyword": "dog bed"}) is None  # a row with no info at all


def test_does_not_drop_a_product_for_containing_a_banned_word_inside_a_longer_word():
    assert keep(item("classic dog bed")) is not None
    assert keep(item("service dog vest")) is not None  # a product, unlike "dog grooming services"
    assert keep(item("unisex hoodie")) is not None


def test_a_keyword_found_under_two_categories_is_dropped_but_two_seeds_of_one_category_are_fine():
    universe: dict = {}
    row = keep(item("dog t shirt", 900))
    assert merge(universe, "pet_supplies", "dog bed", [row]) == 1
    assert merge(universe, "pet_supplies", "dog bowl", [row]) == 0  # same category, already known
    assert [r["keyword"] for r in unambiguous(universe)] == ["dog t shirt"]
    assert merge(universe, "apparel", "t-shirts", [row]) == 0
    assert unambiguous(universe) == []  # now ambiguous
    merge(universe, "apparel", "hoodies", [keep(item("zip hoodie", 800))])
    assert [(r["keyword"], r["category"], r["seed"]) for r in unambiguous(universe)] == [("zip hoodie", "apparel", "hoodies")]
    merge(universe, "footwear", "boots", [keep(item("ankle boots", 700))])
    assert [r["category"] for r in unambiguous(universe)] == ["apparel", "footwear"]  # sorted by category, so a rerun gives the same file


def test_the_cap_refuses_a_call_that_could_cross_it_and_counts_the_real_cost():
    assert round(estimate(1000), 4) == 0.132
    spend = Spend(1.0)
    assert spend.allows(1000)
    spend.add(0.9)
    assert not spend.allows(1000)  # 0.9 + 0.132 > 1.0
    assert spend.allows(250)  # 0.9 + 0.042 <= 1.0
    spend.add(0.1)
    assert not spend.allows(1)  # exactly at the cap: nothing more
