"""topic_text: the words a signal is embedded as (app/signal_text.py)."""

import pytest

from app.signal_text import topic_text

RISING = '"viasox compression socks" is a rising search query related to "compression socks" (Google Trends, US)  up 150% relative to the prior period.'
INTEREST = 'Search interest in "trekking poles" is at 0/100 relative to its own trailing 7 days (Google Trends, US).'
VOLUME = '"yoga mat" gets an estimated 110,000/mo searches on Google (US) via DataForSEO, up 1% vs. the prior period.'


def test_a_rising_search_keeps_the_query_and_the_product_it_was_found_under():
    assert topic_text(RISING) == "viasox compression socks, compression socks"


def test_search_interest_and_search_volume_keep_only_the_keyword():
    assert topic_text(INTEREST) == "trekking poles"
    assert topic_text(VOLUME) == "yoga mat"


@pytest.mark.parametrize("label", ["TikTok:", "X post:", "Instagram post:", "Pinterest pin:", "Threads post:", "YouTube (Donnie B All Day):"])
def test_the_platform_label_is_dropped_and_the_post_kept(label):
    assert topic_text(f"{label} Adjustable dumbbell set review") == "Adjustable dumbbell set review"


def test_the_label_is_matched_whatever_its_case_and_only_at_the_start():
    assert topic_text("tiktok: loud hoodie") == "loud hoodie"
    assert topic_text("Why I stopped using TikTok: a story") == "Why I stopped using TikTok: a story"


def test_other_text_comes_back_as_written():
    for text in ("Recovery sandals are having a moment", "r/CozyPlaces: My nyc apartment!", RISING.replace("is a rising", "was a rising")):
        assert topic_text(text) == text


def test_a_label_with_nothing_after_it_falls_back_to_the_whole_text():
    assert topic_text("TikTok:") == "TikTok:"
    assert topic_text("") == ""


def test_two_unrelated_rising_searches_no_longer_share_their_wording():
    """The reason this exists: the frame around the keyword was most of what the embedding saw."""
    other = RISING.replace("viasox compression socks", "madebyolo cricket bat").replace("compression socks", "cricket bat")
    assert "rising search" not in topic_text(RISING) + topic_text(other)


def test_a_competitor_stores_new_product_is_embedded_as_its_name_without_the_store_or_the_price():
    assert topic_text("New at allbirds.com: Tree Dasher 2, 135.00 USD") == "Tree Dasher 2"
    assert topic_text("New at wildone.com: Custom Dog Tag, 20.00") == "Custom Dog Tag"  # a Shopify price has no currency
    assert topic_text("New at x.com: a product") == "a product"
    assert topic_text("New at ikea.com: BROR Shelving unit - black 33 1/2x21, 160 USD") == "BROR Shelving unit - black 33 1/2x21"
