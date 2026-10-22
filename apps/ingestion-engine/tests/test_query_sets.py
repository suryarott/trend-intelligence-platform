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
