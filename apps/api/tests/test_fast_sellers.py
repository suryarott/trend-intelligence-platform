"""Fast sellers under a phrase (app/fast_sellers.py): only listings that sell at least as much as the typical listing of the same search,
ranked by sales per review, nothing when there are too few listings to know what typical is, and last week's figure alongside."""

from app.fast_sellers import MIN_LISTINGS, PER_PHRASE, pick_fast_sellers


def listing(asin, bought, reviews, price=19.99):
    return {"asin": asin, "title": f"Listing {asin}", "price": price, "reviews": reviews, "bought": bought}


# ten listings; the median of their sales is 3,000
FIELD = [listing(f"F{i}", sales, 5000) for i, sales in enumerate([1000, 1000, 1000, 2000, 3000, 3000, 4000, 5000, 6000, 7000])]


def test_a_listing_must_sell_at_least_as_much_as_the_typical_listing_and_is_then_ranked_by_sales_per_review():
    picked = pick_fast_sellers(FIELD + [
        listing("NEW", 4000, 200),  # sells above typical with few reviews: first
        listing("SMALL", 500, 5),  # a huge ratio but sells below typical: never picked
        listing("BIG", 9000, 9000),
    ])
    assert [p["asin"] for p in picked] == ["NEW", "F9", "F8"][:PER_PHRASE]  # 20 per review, then 1.4 (7,000/5,000), then 1.2
    assert all(p["bought"] >= 3000 for p in picked)


def test_too_few_listings_with_sales_and_reviews_means_nothing_is_picked():
    few = [listing(f"A{i}", 1000 * (i + 1), 100) for i in range(MIN_LISTINGS - 1)]
    assert pick_fast_sellers(few) == []
    unusable = few + [listing("NOSALES", None, 100), listing("NOREVIEWS", 5000, None), listing("ZERO", 5000, 0)]  # these do not count towards the minimum
    assert pick_fast_sellers(unusable) == []
    assert len(pick_fast_sellers(few + [listing("TEN", 5000, 100)])) == PER_PHRASE  # the tenth usable listing is enough


def test_the_earlier_figure_is_carried_for_the_same_listing_and_is_none_when_it_was_not_there():
    picked = pick_fast_sellers(FIELD + [listing("NEW", 4000, 200)], {"NEW": 1000, "F9": None})
    by_asin = {p["asin"]: p for p in picked}
    assert by_asin["NEW"]["bought_before"] == 1000 and by_asin["F9"]["bought_before"] is None
    assert pick_fast_sellers(FIELD + [listing("NEW", 4000, 200)])[0]["bought_before"] is None  # no earlier snapshot at all
