"""The clients' catalogues drive what the collectors search: their product phrases lead
every collector's list, always survive Apify's per-run cap, and a bad read never stops
collection. Plus the Google Trends noise filter."""

import asyncio
import json
import os
from datetime import date

import asyncpg
import pytest

from app import client_keywords, db, query_sets
from app.config import settings
from app.connectors import apify_social as apify
from app.connectors import google_trends as gt
from test_apify_social import _fetch, fake  # noqa: F401  (the mocked Apify API)

ADMIN_DSN = os.environ.get("TEST_ADMIN_DATABASE_URL", "")


@pytest.fixture(autouse=True)
def _clean_client_keywords(monkeypatch):
    monkeypatch.setattr(query_sets, "_client_keywords", [])  # restored after each test


def test_client_keywords_lead_the_fixed_lists_and_are_deduplicated(monkeypatch):
    monkeypatch.setattr(settings, "ingestion_query_categories", "generic")
    query_sets.set_client_keywords(["cricket bat", "Badminton", "protein powder", "cricket bat"])
    keywords = query_sets.active_keywords()
    assert keywords[:3] == ["cricket bat", "Badminton", "protein powder"]  # theirs first, once each
    assert keywords.count("protein powder") == 1 and "running shoes" in keywords  # the fixed list is still there
    query_sets.set_client_keywords([])
    assert query_sets.active_keywords()[0] == "running shoes"


def test_pinned_seeds_are_always_searched_and_the_rest_take_turns():
    seeds = ["cricket bat", "badminton"] + [f"generic {i}" for i in range(10)]
    seen = set()
    for day in range(1, 8):
        picked = apify._fit_seeds(seeds, 5, date(2026, 10, day), pinned=2)
        assert len(picked) == 5 and picked[:2] == ["cricket bat", "badminton"]
        seen |= set(picked)
    assert seen == set(seeds)  # nothing starves
    assert apify._fit_seeds(seeds, 2, date(2026, 10, 1), pinned=5) == ["cricket bat", "badminton"]  # cap smaller than the pin
    assert apify._fit_seeds(seeds, 20, pinned=2) == seeds  # room for everything


def test_apify_really_searches_the_clients_keywords_even_with_a_tiny_cap(fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_platforms", "tiktok")
    monkeypatch.setattr(settings, "ingestion_query_categories", "footwear,outdoor")  # 12 fixed keywords
    monkeypatch.setattr(settings, "apify_max_items_per_platform", 3)
    query_sets.set_client_keywords(["cricket bat", "badminton"])
    _fetch()
    sent = json.dumps([i for _, _, i in fake.starts]).lower()
    assert "cricket bat" in sent and "badminton" in sent  # 3 slots, 2 of them the client's


def test_google_trends_searches_a_few_client_products_first(monkeypatch):
    monkeypatch.setattr(settings, "google_trends_client_keywords_per_run", 2)
    query_sets.set_client_keywords(["cricket bat", "badminton", "yoga mat"])
    own, seeds = gt._plan(set())
    assert seeds[:2] == ["cricket bat", "badminton"] and own == ["cricket bat", "badminton"] and "yoga mat" not in seeds  # capped
    assert set(gt.SEED_KEYWORDS) <= set(seeds)
    query_sets.set_client_keywords(["protein powder"])
    assert gt._plan(set())[1].count("protein powder") == 1  # not searched twice


def test_unrelated_breakout_queries_are_dropped_but_real_ones_stay():
    ok = gt._is_plausible_rising
    assert not ok("protein powder", "learn golang", 91350)  # the junk in the Trends Explorer
    assert not ok("running shoes", "moving company quotes", 85700)
    assert ok("protein powder", "plant protein powder", 91350)  # breakout, but about the same thing
    assert ok("running shoes", "hoka clifton 9", 250)  # unrelated words but ordinary growth
    assert ok("cricket bat", "kashmir willow cricket bat", gt.BREAKOUT_VALUE)


def test_a_failed_read_leaves_the_fixed_lists_in_charge(monkeypatch):
    async def boom():
        raise RuntimeError("relation does not exist")

    monkeypatch.setattr(client_keywords, "client_seed_keywords", boom)
    query_sets.set_client_keywords(["stale"])
    assert asyncio.run(client_keywords.refresh_client_keywords()) == []
    assert query_sets.client_keywords() == []  # no stale phrases kept after a failure


@pytest.mark.skipif(not ADMIN_DSN, reason="TEST_ADMIN_DATABASE_URL not set — DB tests skipped")
def test_the_published_phrases_are_read_best_first_by_the_collector_role():
    async def run():
        conn = await asyncpg.connect(ADMIN_DSN.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await conn.execute("DELETE FROM collector_seed_keywords")
            await conn.executemany("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ($1, $2)",
                                   [("badminton", 1), ("cricket bat", 0), ("pickleball paddles", 2)])
            loaded = await client_keywords.refresh_client_keywords()  # connects as app_ingestion, SELECT only
            assert loaded == ["cricket bat", "badminton", "pickleball paddles"]
            assert query_sets.client_keywords() == loaded
        finally:
            await conn.execute("DELETE FROM collector_seed_keywords")
            await conn.close()

    asyncio.run(run())
