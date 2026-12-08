"""One market per server (MARKET, app/config.py): in India every collector asks for India, TikTok (banned there since 2020) is
never run or paid for, the news comes from Indian trade press, and the Amazon Best Sellers charts (checked on amazon.com only)
are skipped."""

import asyncio

from app import config, tasks
from app.config import MARKETS, settings
from app.connectors import apify_counters, apify_social
from tests.test_apify_counters import TODAY, fake  # noqa: F401 — the fake Apify fixture

IN = MARKETS["IN"]


def test_india_reads_india_everywhere():
    assert (IN.location_code, IN.google_geo, IN.amazon_language, IN.amazon_domain) == (2356, "IN", "en_IN", "www.amazon.in")
    assert not IN.tiktok and MARKETS["US"].tiktok


def test_the_news_comes_from_the_markets_own_feeds(monkeypatch):
    monkeypatch.setattr(config, "MARKET", IN)
    assert [f["name"] for f in settings.news_feeds()][:2] == ["ET Retail", "ET Retail E-commerce"]
    monkeypatch.setattr(config, "MARKET", MARKETS["US"])
    assert "Retail Dive" in [f["name"] for f in settings.news_feeds()]


def test_the_hashtag_counters_never_start_a_tiktok_run_in_india(fake, monkeypatch):  # noqa: F811
    monkeypatch.setattr(apify_counters, "MARKET", IN)
    asyncio.run(apify_counters.collect(["dogbed"], today=TODAY))
    actors = [s[0] for s in fake.starts]
    assert actors and all(a.startswith("instagram-data-api~") for a in actors)


def test_the_social_pull_drops_tiktok_in_india(monkeypatch):
    monkeypatch.setattr(settings, "apify_connector_enabled", True)
    monkeypatch.setattr(settings, "apify_api_token", "t")
    monkeypatch.setattr(settings, "apify_platforms", "tiktok,instagram,youtube")
    monkeypatch.setattr(apify_social, "MARKET", IN)
    keys = [p.key for p in apify_social.ApifySocialConnector().platforms]
    assert "tiktok" not in keys and {"instagram", "youtube"} <= set(keys)


def test_best_sellers_are_skipped_outside_the_us(monkeypatch):
    monkeypatch.setattr(settings, "amazon_bestsellers_enabled", True)
    monkeypatch.setattr(settings, "market", "IN")
    result = asyncio.run(tasks._run_amazon_bestsellers())
    assert result["skipped_disabled"] and "IN" in result["reason"]
