"""Which of a client's products are like a new one (app/lookalikes.py): category, description meaning and price."""

import pytest

from app.lookalikes import pick_lookalikes, similarity


def prod(category="Sports", embedding=None, price=None):
    return {"category": category, "embedding": embedding, "price": price}


def test_the_same_category_and_a_near_price_is_very_alike_and_a_far_price_less_so():
    near, alike = similarity(prod(price=65), prod(price=60))
    far, _ = similarity(prod(price=65), prod(price=650))
    assert alike is True and near > 0.9 and far < near


def test_different_categories_are_not_alike_unless_the_descriptions_mean_nearly_the_same():
    assert similarity(prod("Sports"), prod("Kitchen"))[1] is False
    score, alike = similarity(prod("Sports", [1.0, 0.0]), prod("Kitchen", [0.95, 0.05]))
    assert alike is True  # same meaning, however they were categorised
    _, alike = similarity(prod("Sports", [1.0, 0.0]), prod("Kitchen", [0.0, 1.0]))
    assert alike is False and score is not None


def test_price_alone_does_not_make_two_products_alike():
    assert similarity(prod(None, None, 50), prod(None, None, 50)) == (None, False)
    assert similarity({"category": None, "embedding": None, "price": None}, prod()) == (None, False)


def test_a_missing_component_is_left_out_rather_than_counted_as_a_mismatch():
    score, alike = similarity(prod("Sports", None, None), prod("sports ", None, None))  # case and spaces do not matter
    assert score == 1.0 and alike is True


def test_the_best_few_are_picked_with_a_floor_and_never_include_unrelated_products():
    target = prod("Sports", price=60)
    candidates = {
        "bat": prod("Sports", price=65), "ball": prod("Sports", price=6), "glove": prod("Sports", price=58),
        "mug": prod("Kitchen", price=60), "pads": prod("Sports", price=70), "unknown": prod(None, None, 60),
    }
    picked = pick_lookalikes(target, candidates)
    ids = [k for k, _ in picked]
    assert len(picked) == 3 and "mug" not in ids and "unknown" not in ids
    assert ids[0] in ("bat", "glove") and picked == sorted(picked, key=lambda kv: (-kv[1], str(kv[0])))
    assert pick_lookalikes(target, {}) == []
    assert pick_lookalikes(prod("Sports"), {"mug": prod("Kitchen")}) == []


@pytest.mark.parametrize("a,b", [([0.0, 0.0], [1.0, 0.0]), ([1.0, 0.0], [0.0, 0.0])])
def test_a_zero_description_vector_does_not_crash_or_count(a, b):
    score, alike = similarity(prod("Sports", a), prod("Sports", b))
    assert score == 1.0 and alike is True  # falls back to the category alone


def test_a_product_with_similar_wording_but_no_category_is_not_alike_unless_the_meaning_is_close_enough():
    """No category on either side: only the descriptions and price are compared. Descriptions about 65% alike at the same price
    score well (0.77) but are not close enough in meaning to count; 0.9 alike are."""
    unlabelled = {"category": None, "embedding": [1.0, 0.0], "price": 50}
    far = {"category": None, "embedding": [0.65, 0.76], "price": 50}  # cosine 0.65
    near = {"category": None, "embedding": [0.9, 0.44], "price": 50}  # cosine about 0.9
    score, alike = similarity(unlabelled, far)
    assert score is not None and score >= 0.6 and alike is False
    assert pick_lookalikes(unlabelled, {"far": far}) == []
    assert [k for k, _ in pick_lookalikes(unlabelled, {"far": far, "near": near})] == ["near"]


def test_the_same_category_is_not_enough_when_the_descriptions_and_price_are_nothing_alike():
    target = {"category": "Sports", "embedding": [1.0, 0.0], "price": 10}
    stranger = {"category": "Sports", "embedding": [0.0, 1.0], "price": 1000}
    score, alike = similarity(target, stranger)
    assert alike is True and score is not None and score < 0.6  # same category, but too different overall
    assert pick_lookalikes(target, {"stranger": stranger}) == []
