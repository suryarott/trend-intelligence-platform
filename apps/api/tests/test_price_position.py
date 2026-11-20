"""Competitor price statistics, run on real responses captured in the phase 0 data check
(tests/fixtures/competitor_pricing/) plus hand-built edge cases. No database, no network."""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import price_position as pp
from app.connectors.dataforseo_merchant import parse_search_offers

FIXTURES = Path(__file__).parent / "fixtures" / "competitor_pricing"


def fixture_offers(name: str) -> list[dict]:
    body = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return parse_search_offers(body["tasks"][0]["result"][0])


def offers_at(*prices, currency="USD"):
    return [{"title": f"Item {i}", "price": p, "currency": currency, "seller": f"Seller {i}"} for i, p in enumerate(prices)]


# --- parsing real responses -------------------------------------------------------


@pytest.mark.parametrize("name,count,currency", [
    ("google_us_cricket_bat.json", 55, "USD"), ("google_uk_badminton_racket.json", 45, "GBP"),
    ("google_in_protein_powder.json", 48, "INR"), ("google_de_water_bottle.json", 55, "EUR"),
])
def test_real_responses_give_every_priced_offer_with_a_seller(name, count, currency):
    offers = fixture_offers(name)
    assert len(offers) == count  # the existing parse_candidates would have kept 6
    assert {o["currency"] for o in offers} == {currency}
    assert all(o["seller"] and o["price"] > 0 for o in offers)


def test_parsing_skips_ads_and_unpriced_rows_flattens_carousels_and_counts_duplicates_once():
    row = {"type": "google_shopping_serp", "title": "Racket A", "price": 40, "currency": "USD", "seller": "Walmart", "product_id": "1"}
    result = {"items": [
        {"type": "google_shopping_paid", "title": "Ad", "price": 1, "currency": "USD"},
        {"type": "related_searches", "items": []},
        row, dict(row),  # the same listing, seller and price twice
        {"type": "google_shopping_serp", "title": "No price", "currency": "USD", "seller": "X", "product_id": "2"},
        {"type": "google_shopping_serp", "title": "Zero", "price": 0, "currency": "USD", "product_id": "3"},
        {"type": "google_shopping_carousel", "items": [
            {"type": "google_shopping_serp", "title": "Racket B", "price": 55.5, "currency": "USD", "seller": "REI", "product_id": "4",
             "shopping_url": "https://google.com/x"},
            {"type": "google_shopping_serp", "title": "Racket B", "price": 55.5, "currency": "USD", "seller": "Target", "product_id": "4"},  # other seller
        ]},
    ]}
    offers = parse_search_offers(result)
    assert [(o["title"], o["seller"], o["price"]) for o in offers] == [("Racket A", "Walmart", 40.0), ("Racket B", "REI", 55.5), ("Racket B", "Target", 55.5)]
    assert offers[1]["url"] == "https://google.com/x" and offers[0]["url"] is None


def test_a_marked_down_offer_keeps_its_was_price_and_nonsense_was_prices_are_dropped():
    row = lambda pid, **kw: {"type": "google_shopping_serp", "title": f"Charger {pid}", "price": 33.99, "currency": "USD", "seller": "Best Buy", "product_id": pid, **kw}  # noqa: E731
    offers = parse_search_offers({"items": [row("1", old_price=40), row("2", old_price=33.99), row("3", old_price=20), row("4", old_price=True),
                                            row("5", old_price="40"), row("6")]})
    assert [o["was_price"] for o in offers] == [40.0, None, None, None, None, None]  # only a real number above the price
    twice = parse_search_offers({"items": [row("7"), {"type": "google_shopping_carousel", "items": [row("7", old_price=40)]}]})
    assert [(o["price"], o["was_price"]) for o in twice] == [(33.99, 40.0)]  # the copy without the "was" price came first
    cheap = parse_search_offers({"items": [{**row("8", old_price=True), "price": 0.5}]})
    assert cheap[0]["was_price"] is None  # True is not a price, even when it would compare above one



def test_an_offer_keeps_its_first_https_image():
    row = lambda pid, **kw: {"type": "google_shopping_serp", "title": f"Charger {pid}", "price": 33.99, "currency": "USD", "seller": "Best Buy", "product_id": pid, **kw}  # noqa: E731
    offers = parse_search_offers({"items": [row("1", product_images=["http://x/a.jpg", "https://api.dataforseo.com/cdn/i/1"]), row("2", product_images=None),
                                            row("3", product_images=[None, "javascript:x"])]})
    assert [o["image_url"] for o in offers] == ["https://api.dataforseo.com/cdn/i/1", None, None]


# --- the market band and the client's position, on a real market --------------------


def test_us_cricket_bat_market_band_matches_the_independent_phase_0_analysis():
    market = pp.summarize(fixture_offers("google_us_cricket_bat.json"))["market"]
    assert (market["offers_used"], market["excluded_outliers"], market["currency"]) == (48, 7, "USD")
    assert market["p25"] == pytest.approx(55, rel=0.03) and market["median"] == pytest.approx(117, rel=0.03) and market["p75"] == pytest.approx(220, rel=0.03)
    assert market["sellers"] >= 8 and market["confidence"] == "high"
    assert market["min"] <= market["p25"] <= market["median"] <= market["p75"] <= market["max"]


def test_the_clients_real_cricket_bat_price_in_a_wide_market():
    offers = fixture_offers("google_us_cricket_bat.json")
    result = pp.summarize(offers, own_price=65.39, own_currency="USD")
    own, market = result["own"], result["market"]
    assert own["index"] == pytest.approx(65.39 / market["median"], abs=0.001) and own["index"] < 0.6  # far under the median ...
    assert own["position"] == "typical"  # ... yet inside the typical range, because the market runs from ~$55 to ~$220
    all_prices = sorted(o["price"] for o in offers)
    median_all = (all_prices[len(all_prices) // 2 - 1] + all_prices[len(all_prices) // 2]) / 2 if len(all_prices) % 2 == 0 else all_prices[len(all_prices) // 2]
    kept = [p for p in all_prices if 0.25 * median_all <= p <= 4 * median_all]
    assert len(kept) == 48 and own["cheaper_than_pct"] == round(100 * sum(1 for p in kept if p > 65.39) / len(kept))
    assert own["gap_to_cheapest"] == pytest.approx(65.39 - market["min"], abs=0.01)
    assert result["own_note"] is None
    assert pp.summarize(offers, own_price=20, own_currency="USD")["own"]["position"] == "low"
    assert pp.summarize(offers, own_price=500, own_currency="USD")["own"]["position"] == "high"


def test_closest_matches_find_the_clients_own_listing_first_and_work_in_german():
    close = pp.closest_matches("Premium Kashmir Willow Cricket Bat", fixture_offers("google_us_cricket_bat.json"))
    assert close[0]["title"] == "Premium Kashmir Willow Cricket Bat" and close[0]["match"] == 1.0 and close[0]["seller"] == "A2 Cricket"
    assert len(close) == 5 and [c["match"] for c in close] == sorted((c["match"] for c in close), reverse=True)

    german = pp.closest_matches("Isolierflasche Edelstahl 1L", fixture_offers("google_de_water_bottle.json"))
    assert german and all("isolierflasche" in c["title"].casefold() or "edelstahl" in c["title"].casefold() for c in german)


# --- the rules -----------------------------------------------------------------------


def test_outliers_are_dropped_only_beyond_a_quarter_or_four_times_the_median():
    prices = [100] * 8 + [26, 399, 24, 401]  # median 100: 24 and 401 are out, 26 and 399 stay
    market = pp.summarize(offers_at(*prices))["market"]
    assert (market["offers_used"], market["excluded_outliers"], market["min"], market["max"]) == (10, 2, 26, 399)


def test_position_is_low_typical_or_high_against_the_25th_to_75th_percentile_band():
    offers = offers_at(10, 20, 30, 40, 50)  # p25 = 20, p75 = 40
    at = lambda price: pp.summarize(offers, own_price=price, own_currency="USD")["own"]["position"]  # noqa: E731
    assert (at(19.99), at(20), at(30), at(40), at(40.01)) == ("low", "typical", "typical", "typical", "high")


def test_the_percentile_counts_offers_priced_above_the_client():
    own = pp.summarize(offers_at(10, 20, 30, 40, 50), own_price=25, own_currency="USD")["own"]
    assert own["cheaper_than_pct"] == 60 and own["position"] == "typical"  # 30, 40, 50 are dearer; 25 is inside p25..p75


def test_confidence_rises_with_offers_and_sellers():
    assert [pp.confidence(*c) for c in [(48, 20), (20, 8), (20, 7), (8, 3), (7, 5), (30, 2)]] == ["high", "high", "medium", "medium", "low", "low"]


def test_too_few_offers_is_reported_not_guessed():
    assert pp.summarize(offers_at(10, 20))["state"] == "insufficient"
    assert pp.summarize([])["state"] == "insufficient"


def test_missing_own_price_and_currency_mismatch_show_the_market_but_no_comparison():
    offers = offers_at(10, 20, 30, 40)
    assert pp.summarize(offers)["own"] is None and pp.summarize(offers)["own_note"] == "no_price"
    assert pp.summarize(offers, own_price=0, own_currency="USD")["own_note"] == "no_price"
    mismatch = pp.summarize(offers, own_price=25, own_currency="GBP")
    assert mismatch["own"] is None and mismatch["own_note"] == "currency_mismatch" and mismatch["state"] == "ready"


def test_the_most_common_currency_is_the_market_and_the_rest_are_counted_not_mixed():
    offers = offers_at(10, 20, 30, 40, currency="USD") + offers_at(5000, 6000, currency="INR")
    market = pp.summarize(offers)["market"]
    assert (market["currency"], market["offers_used"], market["other_currency"]) == ("USD", 4, 2)


def test_percentile_interpolates():
    assert [pp.percentile([10, 20, 30, 40, 50], f) for f in (0, 0.25, 0.5, 0.75, 1)] == [10, 20, 30, 40, 50]
    assert pp.percentile([10, 20], 0.5) == 15


def test_median_change_needs_an_earlier_reading_inside_the_window():
    now = datetime(2026, 10, 4, tzinfo=timezone.utc)
    history = [(now - timedelta(days=d), m) for d, m in [(80, 100.0), (45, 95.0), (7, 90.0), (0, 80.0)]]
    assert pp.median_change(history, 30) == {"pct": pytest.approx(-11.1, abs=0.05), "since": (now - timedelta(days=7)).date().isoformat()}
    assert pp.median_change(history, 90)["since"] == (now - timedelta(days=80)).date().isoformat()
    assert pp.median_change(history[-1:], 30) is None
    assert pp.median_change([(now - timedelta(days=40), 100.0), (now, 90.0)], 30) is None


def test_offers_priced_at_zero_or_below_are_not_part_of_the_band():
    """All-negative prices (a parsing slip) kept no offer after the outlier rule and summarize() crashed on min() of nothing."""
    offer = lambda price, seller: {"price": price, "currency": "USD", "seller": seller, "title": "bat"}  # noqa: E731
    assert pp.summarize([offer(-10, "a"), offer(-12, "b"), offer(-15, "c")])["state"] == "insufficient"
    mixed = pp.summarize([offer(-10, "a"), offer(0, "z"), offer(20, "b"), offer(22, "c"), offer(25, "d")], own_price=21)
    assert mixed["state"] == "ready" and mixed["market"]["min"] == 20 and mixed["market"]["offers_used"] == 3
