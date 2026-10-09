"""The on-demand versions of the Google Trends refresh and the search-volume cache that apps/api calls when a client
uploads products: just the given keywords, no per-organisation or per-run caps (the budget is the limit), fresh readings
left alone, and what they cost reported. The paid fetch is faked."""

from datetime import date, timedelta

import pytest

from app import keyword_cache as cache
from app.config import settings
from app.jobs import market_trend_refresh as job

START = date(2021, 10, 3)
KEYWORDS = ["zz dog bed", "zz cricket bat", "zz yoga mat"]


def weekly(values):
    return [(START + timedelta(weeks=i), v) for i, v in enumerate(values)]


@pytest.fixture(autouse=True)
def no_seasonal_outlook(monkeypatch):
    """refresh_search_volume_for also reads the seasonal outlook (a second paid call, tested in test_seasonal_outlook.py). These tests are about
    the volumes and their exact cost, and must never reach DataForSEO, so that step is stubbed out here."""
    async def nothing(keywords, force=False):
        return {"errors": [], "cost_usd": 0.0}

    monkeypatch.setattr("app.seasonal_outlook.refresh_outlook_for", nothing)


@pytest.fixture
async def cleanup(admin_conn):
    yield
    await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword LIKE 'zz %'")
    await admin_conn.execute("DELETE FROM keyword_search_volume WHERE keyword LIKE 'zz %' OR keyword LIKE '% zz'")


async def test_only_the_given_keywords_are_read_and_saved_with_their_curve_and_cost(admin_conn, monkeypatch, cleanup):
    calls = []

    async def fake_fetch(keyword):
        calls.append(keyword)
        return weekly([20] * 108 + [20, 22, 28, 35, 45, 55, 60, 62, 64, 66, 68, 70]), "dataforseo", 0.011

    monkeypatch.setattr(job, "fetch_weekly_interest", fake_fetch)
    out = await job.refresh_market_trends_for(["ZZ  Dog Bed", "zz cricket bat"], max_cost_usd=0.5)
    assert calls == ["zz dog bed", "zz cricket bat"]  # tidied, and nothing else asked: no product or organization needed
    assert (out["keywords"], out["fetched"], out["ok"], out["already_fresh"]) == (2, 2, 2, 0) and out["cost_usd"] == pytest.approx(0.022)
    row = await admin_conn.fetchrow("SELECT status, source, direction, score FROM keyword_market_trends WHERE keyword = 'zz dog bed'")
    assert (row["status"], row["source"], row["direction"]) == ("ok", "dataforseo", "rising") and float(row["score"]) > 80


async def test_a_keyword_with_a_fresh_reading_is_not_paid_for_again(monkeypatch, cleanup):
    calls = []

    async def fake_fetch(keyword):
        calls.append(keyword)
        return weekly([40] * 120), "pytrends", 0.0

    monkeypatch.setattr(job, "fetch_weekly_interest", fake_fetch)
    await job.refresh_market_trends_for(["zz dog bed"])
    calls.clear()
    out = await job.refresh_market_trends_for(["zz dog bed", "zz yoga mat"])
    assert calls == ["zz yoga mat"] and out["already_fresh"] == 1


async def test_it_stops_starting_new_keywords_once_its_budget_is_spent(monkeypatch, cleanup):
    calls = []

    async def fake_fetch(keyword):
        calls.append(keyword)
        return weekly([40] * 120), "dataforseo", 0.011

    monkeypatch.setattr(job, "fetch_weekly_interest", fake_fetch)
    out = await job.refresh_market_trends_for(KEYWORDS, max_cost_usd=0.011)
    assert calls == ["zz dog bed"] and out["fetched"] == 1 and out["skipped_budget"] == 2  # the other two were not started
    assert out["cost_usd"] == pytest.approx(0.011)


async def test_the_per_run_cap_of_the_scheduled_job_does_not_limit_an_upload(monkeypatch, cleanup):
    monkeypatch.setattr(settings, "market_trend_max_keywords_per_run", 1)

    async def fake_fetch(keyword):
        return weekly([40] * 120), "pytrends", 0.0

    monkeypatch.setattr(job, "fetch_weekly_interest", fake_fetch)
    assert (await job.refresh_market_trends_for(KEYWORDS))["fetched"] == 3


async def test_a_failing_provider_is_recorded_per_keyword_and_the_rest_still_run(admin_conn, monkeypatch, cleanup):
    async def fake_fetch(keyword):
        if keyword == "zz dog bed":
            raise RuntimeError("Google said 429")
        return weekly([40] * 120), "pytrends", 0.0

    monkeypatch.setattr(job, "fetch_weekly_interest", fake_fetch)
    out = await job.refresh_market_trends_for(["zz dog bed", "zz yoga mat"])
    assert (out["failed"], out["ok"]) == (1, 1)
    assert "429" in await admin_conn.fetchval("SELECT error FROM keyword_market_trends WHERE keyword = 'zz dog bed'")


async def test_no_keywords_does_nothing():
    out = await job.refresh_market_trends_for([])
    assert (out["keywords"], out["fetched"]) == (0, 0)


# --- search volume ------------------------------------------------------------------------------------------------


class FakeVolume:
    def __init__(self):
        self.cost_usd = 0.0
        self.asked = []

    async def fetch_search_volume(self, keywords):
        self.asked.append(keywords)
        self.cost_usd += 0.05
        return {k: {"search_volume": 1000 + i, "search_volume_growth_pct": 12.5} for i, k in enumerate(keywords)}, []


async def test_search_volume_is_fetched_only_for_what_is_not_cached_and_the_cost_is_reported(admin_conn, monkeypatch, cleanup):
    fake = FakeVolume()
    monkeypatch.setattr(cache, "DataForSeoClickstreamConnector", lambda: fake)
    monkeypatch.setattr(cache, "settings_enabled", lambda: True)
    first = await cache.refresh_search_volume_for(["ZZ Dog Bed", "zz yoga mat"])
    assert (first["fetched"], first["already_fresh"], first["cost_usd"]) == (2, 0, 0.05) and fake.asked == [["zz dog bed", "zz yoga mat"]]
    assert await admin_conn.fetchval("SELECT count(*) FROM keyword_search_volume WHERE keyword LIKE 'zz %'") == 2

    second = await cache.refresh_search_volume_for(["zz dog bed", "zz cricket bat"])
    assert fake.asked[-1] == ["zz cricket bat"] and (second["fetched"], second["already_fresh"]) == (1, 1)  # only the new one was paid for


async def test_search_volume_says_plainly_when_the_source_is_switched_off(monkeypatch, cleanup):
    monkeypatch.setattr(cache, "settings_enabled", lambda: False)
    out = await cache.refresh_search_volume_for(["zz dog bed"])
    assert out["fetched"] == 0 and out["errors"] == ["DataForSEO is switched off"] and out["cost_usd"] == 0.0
    assert (await cache.refresh_search_volume_for([]))["keywords"] == 0


def test_the_two_on_demand_tasks_are_registered_under_the_names_apps_api_calls():
    from app.celery_app import celery_app

    import app.tasks  # noqa: F401 — registers the tasks

    assert {"app.tasks.run_market_trend_refresh_for", "app.tasks.run_search_volume_for"} <= set(celery_app.tasks)


class FakeVolumeByPhrase:
    """Search volume from a table: phrases not in it come back with no volume (0), as Google's clickstream does for a long phrase."""

    def __init__(self, table):
        self.table, self.cost_usd, self.asked = table, 0.0, []

    async def fetch_search_volume(self, keywords):
        self.asked.append(list(keywords))
        self.cost_usd += 0.01
        return {k: {"search_volume": self.table.get(k, 0), "search_volume_growth_pct": None} for k in keywords}, []


async def test_a_phrase_with_no_volume_is_also_looked_up_under_its_broader_phrases(admin_conn, monkeypatch, cleanup):
    fake = FakeVolumeByPhrase({"laptop stand zz": 5400, "dog bed zz": 33100})  # a trailing "zz" marks the test's rows (the phrase's start is what is dropped)
    monkeypatch.setattr(cache, "DataForSeoClickstreamConnector", lambda: fake)
    monkeypatch.setattr(cache, "settings_enabled", lambda: True)
    out = await cache.refresh_search_volume_for(["foldable aluminum laptop stand zz", "dog bed zz"])
    # the long phrase has none, so its broader phrases are asked for ("dog bed zz" has volume and is not), down to two words
    assert fake.asked[1] == ["aluminum laptop stand zz", "laptop stand zz", "stand zz"] and len(fake.asked) == 2
    assert out["broader"] == {"phrases": 3, "fetched": 3} and out["fetched"] == 2 and out["cost_usd"] == 0.02
    rows = {r["keyword"]: r["search_volume"] for r in await admin_conn.fetch("SELECT keyword, search_volume FROM keyword_search_volume WHERE keyword LIKE '% zz'")}
    assert rows["laptop stand zz"] == 5400 and rows["foldable aluminum laptop stand zz"] == 0  # each phrase keeps its own number

    # a repeat pays for nothing: everything, broader phrases included, is cached
    again = await cache.refresh_search_volume_for(["foldable aluminum laptop stand zz", "dog bed zz"])
    assert len(fake.asked) == 2 and fake.cost_usd == 0.02 and again["broader"] == {"phrases": 3, "fetched": 0}  # no new call, no new cost


async def test_a_cached_phrase_with_no_volume_still_gets_its_broader_phrases_looked_up(monkeypatch, cleanup):
    fake = FakeVolumeByPhrase({})
    monkeypatch.setattr(cache, "DataForSeoClickstreamConnector", lambda: fake)
    monkeypatch.setattr(cache, "settings_enabled", lambda: True)
    await cache.refresh_search_volume_for(["braided usb cable 2m zz"])
    assert fake.asked[0] == ["braided usb cable 2m zz"] and fake.asked[1] == ["2m zz", "cable 2m zz", "usb cable 2m zz"]
    asked_before = len(fake.asked)
    out = await cache.refresh_search_volume_for(["braided usb cable 2m zz"])  # fresh in the cache, still empty, broader ones fresh too
    assert len(fake.asked) == asked_before and out["already_fresh"] == 1
