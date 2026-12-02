"""Meta Ad Library (app/connectors/meta_ad_library.py and the daily task): an answer becomes one row per ad with its advertiser and start day,
a changed answer is reported and never stored as "no ads", the search runs in the server's country through treg, an empty balance stops
the run, and the task takes only phrases that are due, only when it is switched on, and stops at its budget."""

import asyncio
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app import tasks
from app.config import settings
from app.connectors import meta_ad_library as mal

DAY = date(2026, 11, 26)
STARTED = int(datetime(2026, 11, 20, 15, tzinfo=timezone.utc).timestamp())


def ad(ad_id, page, **over):
    base = {"ad_archive_id": ad_id, "page_id": f"p-{page}", "page_name": page, "is_active": True, "start_date": STARTED,
            "publisher_platform": ["FACEBOOK", "INSTAGRAM"], "snapshot": {"body": {"text": "never stored"}}}
    return {**base, **over}


def test_an_answer_becomes_one_row_per_ad_with_its_advertiser_and_start_day_and_never_its_text():
    search, rows = mal.parse_ads("cat litter", "US", DAY, {"searchResultsCount": 4100, "searchResults": [
        ad("1", "Brand A"), ad("1", "Brand A"),  # the same ad twice: kept once
        ad("2", "  Brand   B ", start_date=None, publisher_platform="FACEBOOK"),  # names tidied; a missing day and odd platforms stay empty
        ad("", "Brand C"), ad("3", ""), "not an ad",  # no id, no advertiser, not a dict
    ]})
    assert search == {"captured_on": DAY, "country": "US", "phrase": "cat litter", "ads_returned": 2, "reported_total": 4100}
    assert [(r["ad_id"], r["page_name"], r["page_id"], r["started_on"], r["platforms"]) for r in rows] == [
        ("1", "Brand A", "p-Brand A", date(2026, 11, 20), ["FACEBOOK", "INSTAGRAM"]), ("2", "Brand B", "p-  Brand   B", None, [])]
    assert all("never stored" not in str(r) for r in rows)


def test_a_search_with_no_ads_is_a_search_and_a_changed_answer_is_an_error():
    search, rows = mal.parse_ads("jhumka earrings", "IN", DAY, {"searchResults": [], "searchResultsCount": "lots"})
    assert (search["ads_returned"], search["reported_total"], rows) == (0, None, [])
    for body in ({"results": []}, [], None):
        with pytest.raises(mal.MetaAdsResponseError):
            mal.parse_ads("jhumka earrings", "IN", DAY, body)


def _connector(monkeypatch, handler):
    monkeypatch.setattr(settings, "treg_token", "team-token")
    real = httpx.AsyncClient
    monkeypatch.setattr(mal.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return mal.MetaAdLibraryConnector()


@pytest.mark.parametrize("market", ["US", "IN"])
def test_each_phrase_is_searched_in_the_servers_country_through_treg_and_one_failure_does_not_stop_the_rest(monkeypatch, market):
    monkeypatch.setattr(settings, "market", market)
    seen = []

    def handler(request):
        seen.append((request.headers["X-Treg-Token"], dict(request.url.params)))
        query = request.url.params["query"]
        if query == "broken":
            return httpx.Response(502, headers={"X-Treg-Error": "1"})
        if query == "changed":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(200, json={"searchResults": [ad("9", "Brand Z")], "searchResultsCount": 12})

    result = asyncio.run(_connector(monkeypatch, handler).fetch_for(["cat litter", "broken", "changed", "resistance bands"], DAY))
    assert [p["query"] for _, p in seen] == ["cat litter", "broken", "changed", "resistance bands"]
    assert all(token == "team-token" and p["country"] == market and p["status"] == "ACTIVE" for token, p in seen)
    assert [s["phrase"] for s in result.searches] == ["cat litter", "resistance bands"]
    assert [(r["phrase"], r["country"]) for r in result.ads] == [("cat litter", market), ("resistance bands", market)]
    assert [f.split(":")[0] for f in result.failed] == ["broken", "changed"]
    assert result.cost_usd == pytest.approx(3 * mal.COST_PER_SEARCH_USD)  # the changed answer was still a paid call


def test_an_empty_treg_balance_stops_the_run(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.url.params["query"])
        return httpx.Response(402)

    result = asyncio.run(_connector(monkeypatch, handler).fetch_for(["a", "b", "c"], DAY))
    assert calls == ["a"] and len(result.failed) == 3 and result.cost_usd == 0


def test_the_connector_refuses_to_start_without_a_token(monkeypatch):
    monkeypatch.setattr(settings, "treg_token", "")
    with pytest.raises(RuntimeError, match="TREG_TOKEN"):
        mal.MetaAdLibraryConnector()


def _wire_task(monkeypatch, *, phrases, last, switch=True, budget=True, no_ads=()):
    monkeypatch.setattr(settings, "meta_ads_enabled", True)
    monkeypatch.setattr(settings, "treg_token", "team-token")
    monkeypatch.setattr(settings, "meta_ads_refresh_days", 6)
    monkeypatch.setattr(settings, "market", "IN")
    searched, reserved = [], []

    async def seeds():
        return phrases

    async def dates(ps, country):
        assert country == "IN"
        return {p: d for p, d in last.items() if p in ps}

    async def on(name):
        assert name == "meta_ads"
        return switch

    async def reserve(source, limit, period, cost):
        reserved.append((source, limit, period, cost))
        return budget

    async def count(rows):
        return len(rows)

    class FakeConnector:
        async def fetch_for(self, ps, captured_on):
            searched.extend(ps)
            return mal.MetaAdsResult(searches=[{"phrase": p} for p in ps])

    monkeypatch.setattr(tasks, "client_seed_keywords", seeds)
    async def without_ads(ps, country, since):
        assert country == "IN" and since == datetime.now(timezone.utc).date() - timedelta(days=6)
        return {p for p in ps if p in no_ads}

    monkeypatch.setattr(tasks, "meta_ad_search_dates", dates)
    monkeypatch.setattr(tasks, "phrases_without_meta_ads", without_ads)
    monkeypatch.setattr(tasks, "switch_is_on", on)
    monkeypatch.setattr(tasks, "try_reserve", reserve)
    monkeypatch.setattr(tasks, "insert_meta_ad_searches", count)
    monkeypatch.setattr(tasks, "insert_meta_ads", count)
    monkeypatch.setattr(mal, "MetaAdLibraryConnector", FakeConnector)
    return searched, reserved


def test_the_task_takes_only_the_phrases_that_are_due_up_to_the_run_cap(monkeypatch):
    today = datetime.now(timezone.utc).date()
    searched, reserved = _wire_task(monkeypatch, phrases=["new", "old", "fresh", "older"],
                                    last={"old": today - timedelta(days=6), "fresh": today - timedelta(days=2), "older": today - timedelta(days=9)})
    monkeypatch.setattr(settings, "meta_ads_max_phrases_per_run", 2)
    summary = asyncio.run(tasks._run_meta_ads())
    assert searched == ["new", "old"] and summary["due"] == 2 and summary["searches"] == 2
    assert reserved == [("treg_meta_ads", settings.meta_ads_daily_search_budget, "day", 2)]


def test_nothing_due_means_no_paid_call(monkeypatch):
    today = datetime.now(timezone.utc).date()
    searched, reserved = _wire_task(monkeypatch, phrases=["fresh"], last={"fresh": today})
    assert asyncio.run(tasks._run_meta_ads()) == {"phrases": 1, "due": 0, "no_ads_per_scraper": 0}
    assert searched == [] and reserved == []


def test_a_phrase_the_scraper_counted_no_ads_for_is_not_bought(monkeypatch):
    """The scraper's free count of 0 active ads means no brands to list: the paid search skips it, and the run cap goes to the others."""
    searched, reserved = _wire_task(monkeypatch, phrases=["quiet", "busy", "new"], last={}, no_ads={"quiet"})
    monkeypatch.setattr(settings, "meta_ads_max_phrases_per_run", 2)
    summary = asyncio.run(tasks._run_meta_ads())
    assert searched == ["busy", "new"] and summary["no_ads_per_scraper"] == 1
    assert reserved == [("treg_meta_ads", settings.meta_ads_daily_search_budget, "day", 2)]


@pytest.mark.parametrize("what", ["env", "token", "switch", "budget"])
def test_the_task_does_nothing_and_says_why_when_it_is_off_or_out_of_budget(monkeypatch, what):
    searched, _ = _wire_task(monkeypatch, phrases=["new"], last={}, switch=what != "switch", budget=what != "budget")
    if what == "env":
        monkeypatch.setattr(settings, "meta_ads_enabled", False)
    if what == "token":
        monkeypatch.setattr(settings, "treg_token", "")
    summary = asyncio.run(tasks._run_meta_ads())
    assert summary["skipped_disabled"] is True and searched == []
