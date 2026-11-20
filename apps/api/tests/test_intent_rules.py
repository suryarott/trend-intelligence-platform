"""Buying intent and brand-launch language by rules (app/intent_rules.py), on signal texts seen in production (US and India)."""

import pytest

from app.intent_rules import brand_launch, purchase_intent


@pytest.mark.parametrize("source, text", [
    ("scrape_amazon_charts", "EM5 Most Wanted Perfume for Men | Warm Vanilla Woody & Spicy Fragrance: new at #5 on Amazon"),
    ("scrape_search", "Pigeon Special and 2 L, 3 L, 5 L Outer Lid Induction Bottom Pressure Cooker: 0.1 new reviews a day"),
    ("scrape_generic_product", "12 Pack Halloween Bats Halloween Decorations LED Bats Wall Decor Indoor: 3.4 new reviews a day"),
    ("apify_instagram", "Instagram post: Thread Bangles ✨ DM to order #threadwork #bangleset"),
    ("apify_instagram", "Instagram post: Tracksuits available Price : 120,000ugx #badmintonequipment"),
    ("apify_youtube", "YouTube (VLOGSTAN): सबसे सस्ता Car Accessories ₹200/- Android Stereo"),
    ("apify_youtube", "YouTube (CREATIVE AMAN): Branded Lot माल 35/- Export Surplus | Wholesale Winter Clothes"),
    ("scrape_youtube_search", "Don't Gift the Wrong Speaker! JBL vs Sony 2026 Holiday Buyer's Guide"),
    ("scrape_youtube_search", "Sockwell Men's Elevation Compression Sock Review (2026) - Is It Worth the Hype?"),
    ("google_trends", '"cheap yoga mat" is a rising search query related to "yoga mat" (Google Trends, US) — up 40%'),
    ("scrape_pinterest_trends", "kurti price in india"),
    ("scrape_youtube_search", "#AD Fuzzy, cozy socks for the season. Gift ready too!"),
])
def test_listings_and_buying_words_are_buying_intent(source, text):
    assert purchase_intent(source, text) is True


@pytest.mark.parametrize("source, text", [
    ("google_trends", '"foldable laptop stand" is a rising search query related to "laptop stand" (Google Trends, US) — up 40% relative to the prior period.'),
    ("google_trends", 'Search interest in "stud earrings" is at 55/100 relative to its own trailing 7 days (Google Trends, US).'),
    ("dataforseo_keywords", '"kurti for women" gets an estimated 368,000/mo searches on Google (US) via DataForSEO, up 43% vs. the prior period.'),
    ("apify_tiktok", "TikTok: 20 years ago I walked into my first yoga class. I'll forever choose my mat #yoga"),
    ("scrape_youtube_search", "DEEP In The Woods! Overnight Creekside Backpack Camping!"),
    ("scrape_pinterest_trends", "rangoli design for dhanteras"),
    ("apify_tiktok", "TikTok: I ordered in order to test it"),  # "order" alone is not buying language
    (None, None),
])
def test_other_searches_and_posts_are_not(source, text):
    assert purchase_intent(source, text) is False


@pytest.mark.parametrize("text", [
    "New at allbirds.com: Tree Dasher 2, 135.00 USD",
    "YouTube (Nike): Introducing the Pegasus 42",
    "Sephora unveils its holiday collection",
    "Our new collection drops Friday — pre-order now",
    "Coming soon: the limited edition gold kundan set",
])
def test_launch_language_and_new_store_products_are_brand_launches(text):
    assert brand_launch(text) is True


@pytest.mark.parametrize("text", [
    "OLIXIS Space Heater: new at #30 on Amazon Best Sellers",  # a chart entry, not a launch
    '"magic shine bike lights" is a rising search query related to "bike lights" (Google Trends, US)',
    "TikTok: When crazy attack meets crazy defence #BWFWorldTour",
    "",
    None,
])
def test_everything_else_is_not(text):
    assert brand_launch(text) is False
