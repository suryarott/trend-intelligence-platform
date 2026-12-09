import pytest

from app import query_sets
from app.config import settings


def test_generic_is_the_original_seeds(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_query_categories", "generic")
    assert query_sets.active_keywords() == [
        "running shoes", "recovery sandals", "skincare routine", "protein powder", "hiking gear", "wireless earbuds"]
    assert "skincareroutine" in query_sets.active_hashtags()


def test_categories_merge_and_dedupe(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_query_categories", "footwear, generic")
    keywords = query_sets.active_keywords()
    assert len(keywords) == len({k.lower() for k in keywords})
    assert "trail running shoes" in keywords and keywords.count("running shoes") == 1
    subs = query_sets.active_subreddits()
    assert len(subs) == len({s.lower() for s in subs})  # "Sneakers" and "sneakers" are one subreddit


def test_unknown_category_rejected(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_query_categories", "fashion")
    with pytest.raises(RuntimeError):
        query_sets.active_keywords()


def test_the_industries_clients_chose_add_their_sets_after_the_configured_ones(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_query_categories", "generic")
    query_sets.set_chosen_industries({"Pet Supplies", "Apparel & Footwear", "Toys & Games"})  # toys has no set: its market ideas cover it
    keywords = query_sets.active_keywords()
    assert keywords[:6] == ["running shoes", "recovery sandals", "skincare routine", "protein powder", "hiking gear", "wireless earbuds"]
    assert "streetwear outfit" in keywords and "trail running shoes" in keywords and "dog bed" in keywords
    assert len(keywords) == len({k.lower() for k in keywords})
    query_sets.set_chosen_industries(set())
    assert len(query_sets.active_keywords()) == 6


def test_an_india_server_searches_indian_phrases_for_the_owners_categories(monkeypatch):
    monkeypatch.setattr(settings, "market", "IN")
    monkeypatch.setattr(settings, "ingestion_query_categories", "generic")
    query_sets.set_chosen_industries([])
    assert query_sets.active_keywords()[:2] == ["kurti for women", "saree"]  # the default never searches US phrases in India
    query_sets.set_chosen_industries(["Apparel & Footwear", "Pet Supplies"])
    words = query_sets.active_keywords()
    assert "banarasi saree" in words and "oversized t shirt men" in words and "dog bed" not in words  # no India set for pets: market ideas only
    assert query_sets.active_subreddits() == []  # Reddit is skipped in India
    monkeypatch.setattr(settings, "market", "US")
    query_sets.set_chosen_industries(["Apparel & Footwear"])
    assert "linen pants" in query_sets.active_keywords() and "kurti for women" not in query_sets.active_keywords()


def test_hashtags_keep_only_letters_and_digits_the_way_apify_accepts_them():
    # IN 2026-12-08: "Apify 400: input.hashtags.9 must match pattern" for a tag made from a phrase with a hyphen
    from app.query_sets import as_hashtag
    assert as_hashtag("Co-ord Set for Women") == "coordsetforwomen"
    assert as_hashtag("kid's rain boots & socks") == "kidsrainbootssocks"
    assert as_hashtag("Kurta Set 2026") == "kurtaset2026"
    assert as_hashtag("- & -") == ""
