"""Google Trends collection: the clients' own keywords go to DataForSEO first (reliable
from our server), pytrends is the free backup, both give identical signals, nothing is
fetched twice in a day, and the paid route is capped. DataForSEO is mocked (no network, no spend)."""

import asyncio
import json
from datetime import date

import httpx
import pytest

from app import query_sets
from app.config import settings
from app.connectors import google_trends as gt

TODAY = date(2026, 10, 4)

EXPLORE = {
    "status_code": 20000,
    "tasks": [{
        "status_code": 20000, "cost": 0.011,
        "result": [{"items": [
            {"type": "google_trends_graph", "data": [
                {"values": [None], "missing_data": True}, {"values": [41], "missing_data": False},
                {"values": [36], "missing_data": False}, {"values": [None], "missing_data": True}]},
            {"type": "google_trends_queries_list", "data": {"top": [{"query": "cricket ball", "value": 100}], "rising": [
                {"query": "a2 cricket bat", "value": 63850},    # about the same thing: kept
                {"query": "shaun of the dead", "value": 34700},  # unrelated breakout: dropped
                {"query": "kashmir willow cricket bat", "value": 250},
            ]}},
        ]}],
    }],
}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(query_sets, "_client_keywords", [])


@pytest.fixture
def world(monkeypatch):
    """No network, no Redis: an in-memory 'done today' set, a daily-budget counter, and a DataForSEO mock."""
    state = {"done": set(), "reserved": 0, "dfs_calls": [], "pytrends_calls": [], "sleeps": [], "dfs_status": 20000, "refuse_pytrends": set(), "archived": []}

    async def done_today(_source):
        return set(state["done"])

    async def mark_done(_source, member):
        state["done"].add(member)

    async def try_reserve(_source, limit, period="day", cost=1):
        state["reserved"] += cost
        return state["reserved"] <= limit

    async def sleep(seconds):
        state["sleeps"].append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        state["dfs_calls"].append(json.loads(request.content)[0]["keywords"][0])
        if state["dfs_status"] != 20000:
            return httpx.Response(200, json={"status_code": state["dfs_status"], "tasks": [{"status_code": state["dfs_status"], "status_message": "boom"}]})
        return httpx.Response(200, json=EXPLORE)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(gt.httpx, "AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(gt, "done_today", done_today)
    monkeypatch.setattr(gt, "mark_done", mark_done)
    monkeypatch.setattr(gt, "try_reserve", try_reserve)
    async def archive(kind, source, data, **meta):
        state["archived"].append({"kind": kind, "source": source, "data": data, "meta": meta})

    monkeypatch.setattr(gt, "archive", archive)
    monkeypatch.setattr(gt.asyncio, "sleep", sleep)
    monkeypatch.setattr(settings, "google_trends_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_login", "x")
    monkeypatch.setattr(settings, "dataforseo_password", "y")
    monkeypatch.setattr(settings, "google_trends_dataforseo_keywords_per_day", 8)
    monkeypatch.setattr(gt, "SEED_KEYWORDS", ["running shoes", "hiking gear"])

    def pytrends(self, keyword, today):
        state["pytrends_calls"].append(keyword)
        if keyword in state["refuse_pytrends"]:
            raise RuntimeError("Google said sorry")
        self._raw = {**getattr(self, "_raw", {}), keyword: {"interest_over_time": [{"date": "2026-10-04", keyword: 29}], "related_queries": {"rising": None}}}
        return gt._build_signals(keyword, today, 29, [("kashmir willow cricket bat", 120)], "pytrends")

    monkeypatch.setattr(gt.GoogleTrendsConnector, "__init__", lambda self: (setattr(self, "cost_usd", 0.0), setattr(self, "dataforseo_calls", 0))[0])
    monkeypatch.setattr(gt.GoogleTrendsConnector, "_fetch_keyword", pytrends)
    return state


def _run():
    connector = gt.GoogleTrendsConnector()
    items, failed = asyncio.run(connector.fetch_signals())
    return connector, items, failed


def test_dataforseo_signals_have_the_same_shape_as_pytrends_and_drop_unrelated_queries(world):
    query_sets.set_client_keywords(["cricket bat"])
    connector, items, failed = _run()
    cricket = [i for i in items if i["query"] == "cricket bat"]
    assert [i["collector"] for i in cricket] == ["dataforseo_trends"] * 3 and failed == []
    interest = cricket[0]
    assert interest["raw_text"] == 'Search interest in "cricket bat" is at 36/100 relative to its own trailing 7 days (Google Trends, US).'
    assert interest["external_id"].startswith("interest-cricket bat-") and interest["engagement"] == 36 * gt.INTEREST_ENGAGEMENT_SCALE
    rising = {i["external_id"].split("-", 2)[2].rsplit("-", 3)[0] for i in cricket[1:]}
    assert rising == {"a2 cricket bat", "kashmir willow cricket bat"}  # "shaun of the dead" is gone
    assert (connector.dataforseo_calls, round(connector.cost_usd, 4)) == (1, 0.011)
    # the same keyword from pytrends has the same text format and key, so the two dedupe
    same = gt._build_signals("cricket bat", TODAY, 36, [("a2 cricket bat", 63850)], "pytrends")
    assert same[0]["raw_text"] == interest["raw_text"] and same[0]["external_id"].rsplit("-", 3)[0] == interest["external_id"].rsplit("-", 3)[0]


def test_clients_keywords_use_dataforseo_and_the_fixed_watchlist_uses_only_pytrends(world):
    query_sets.set_client_keywords(["cricket bat", "badminton"])
    _run()
    assert world["dfs_calls"] == ["cricket bat", "badminton"]
    assert world["pytrends_calls"] == ["running shoes", "hiking gear"]  # never DataForSEO, never paid for
    assert world["sleeps"] == [gt.REQUEST_DELAY_SECONDS]  # spacing only between the two pytrends calls


def test_a_dataforseo_failure_falls_back_to_pytrends_without_losing_the_keyword(world):
    world["dfs_status"] = 40501
    query_sets.set_client_keywords(["cricket bat"])
    connector, items, failed = _run()
    assert world["pytrends_calls"][0] == "cricket bat" and failed == [] and connector.dataforseo_calls == 0
    assert any(i["query"] == "cricket bat" and i["collector"] == "pytrends" for i in items)


def test_the_daily_dataforseo_budget_is_a_hard_cap(world, monkeypatch):
    monkeypatch.setattr(settings, "google_trends_dataforseo_keywords_per_day", 1)
    monkeypatch.setattr(settings, "google_trends_client_keywords_per_run", 3)
    query_sets.set_client_keywords(["cricket bat", "badminton", "yoga mat"])
    connector, _, _ = _run()
    assert world["dfs_calls"] == ["cricket bat"] and connector.dataforseo_calls == 1  # one paid call
    assert world["pytrends_calls"][:2] == ["badminton", "yoga mat"]  # the rest go to the free route


def test_a_keyword_collected_today_is_not_fetched_again_and_a_refused_one_is_retried(world):
    query_sets.set_client_keywords(["cricket bat", "badminton"])
    world["refuse_pytrends"] = {"badminton"}
    world["dfs_status"] = 40501  # force the free route for both so one can be refused
    _, _, failed = _run()
    assert failed == ["badminton"] and "cricket bat" in world["done"] and "badminton" not in world["done"]

    world["pytrends_calls"].clear(); world["dfs_calls"].clear(); world["refuse_pytrends"] = set()
    _, _, failed = _run()  # the next run, same day
    assert failed == [] and world["pytrends_calls"][0] == "badminton"
    assert "cricket bat" not in world["pytrends_calls"] + world["dfs_calls"]  # already done today


def test_without_dataforseo_configured_everything_uses_pytrends(world, monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", False)
    query_sets.set_client_keywords(["cricket bat"])
    connector, _, _ = _run()
    assert world["dfs_calls"] == [] and world["pytrends_calls"][0] == "cricket bat" and connector.cost_usd == 0


# --- every call leaves a record in the raw archive (S3) ----------------------------------------------


def test_the_dataforseo_answer_and_the_pytrends_rows_are_both_saved_untouched(world):
    query_sets.set_client_keywords(["cricket bat"])
    _run()
    by_source = {}
    for saved in world["archived"]:
        by_source.setdefault(saved["source"], []).append(saved)
    (dfs,) = by_source["dataforseo_trends"]
    assert dfs["kind"] == "ingestion" and dfs["meta"] == {"keyword": "cricket bat"} and dfs["data"] == EXPLORE  # the whole answer, as received
    assert {s["meta"]["keyword"] for s in by_source["pytrends"]} == {"running shoes", "hiking gear"}  # the watchlist, pytrends only
    assert by_source["pytrends"][0]["data"]["interest_over_time"][0]["date"] == "2026-10-04"


def test_a_refused_dataforseo_call_is_saved_and_the_free_route_still_runs(world):
    world["dfs_status"] = 40501
    query_sets.set_client_keywords(["cricket bat"])
    _run()
    first = world["archived"][0]
    assert first["source"] == "dataforseo_trends" and first["data"]["tasks"][0]["status_code"] == 40501  # the refusal itself is kept
    assert any(s["source"] == "pytrends" and s["meta"]["keyword"] == "cricket bat" for s in world["archived"])


def test_a_pytrends_failure_is_saved_as_a_failed_call(world, monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", False)
    world["refuse_pytrends"] = {"running shoes"}
    _run()
    failed = [s for s in world["archived"] if s["meta"].get("status") == "failed"]
    assert len(failed) == 1 and failed[0]["source"] == "pytrends" and failed[0]["meta"]["keyword"] == "running shoes"
    assert "Google said sorry" in failed[0]["data"]["error"]

