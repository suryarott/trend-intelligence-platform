"""The weekly market-trend fetch saves every answer it gets (DataForSEO, refusals included, and the
pytrends rows) to the raw archive. DataForSEO and pytrends are faked; no network, no spend."""

import asyncio
import json
from datetime import date

import httpx
import pytest

from app.config import settings
from app.connectors import google_trends as gt


@pytest.fixture
def world(monkeypatch):
    state = {"archived": [], "dfs": (200, {"status_code": 20000, "tasks": [{"status_code": 20000, "cost": 0.011, "result": [{"items": [
        {"type": "google_trends_graph", "data": [{"date_from": "2026-09-27", "values": [41], "missing_data": False}]}]}]}]}),
             "pytrends_error": None}

    async def archive(kind, source, data, **meta):
        state["archived"].append({"kind": kind, "source": source, "data": data, "meta": meta})

    async def reserve(*_a, **_k):
        return True

    def handler(request: httpx.Request) -> httpx.Response:
        status, body = state["dfs"]
        return httpx.Response(status, json=body) if isinstance(body, dict) else httpx.Response(status, text=body)

    def pytrends_sync(keyword):
        if state["pytrends_error"]:
            raise RuntimeError(state["pytrends_error"])
        return [(date(2026, 9, 27), 7)], [{"date": "2026-09-27", keyword: 7}]

    real = httpx.AsyncClient
    monkeypatch.setattr(gt, "archive", archive)
    monkeypatch.setattr(gt, "try_reserve", reserve)
    monkeypatch.setattr(gt.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(gt, "_pytrends_sync", pytrends_sync)
    monkeypatch.setattr(settings, "dataforseo_connector_enabled", True)
    monkeypatch.setattr(settings, "dataforseo_login", "login")
    monkeypatch.setattr(settings, "dataforseo_password", "password")
    monkeypatch.setattr(settings, "market_trend_providers", "dataforseo,pytrends")
    monkeypatch.setattr(settings, "market_trend_pytrends_delay_seconds", 0)
    return state


def fetch(keyword="cricket bat"):
    return asyncio.run(gt.fetch_weekly_interest(keyword))


def test_the_dataforseo_answer_is_saved_whole(world):
    series, provider, cost = fetch()
    assert provider == "dataforseo" and series == [(date(2026, 9, 27), 41)]
    (saved,) = world["archived"]
    assert (saved["kind"], saved["source"], saved["meta"]) == ("forecasting", "dataforseo_trends", {"keyword": "cricket bat"})
    assert saved["data"] == world["dfs"][1]


def test_a_refusal_is_saved_and_the_pytrends_rows_are_saved_after_it(world):
    world["dfs"] = (200, {"status_code": 20000, "tasks": [{"status_code": 40501, "status_message": "Invalid Field"}]})
    series, provider, _ = fetch()
    assert provider == "pytrends" and series == [(date(2026, 9, 27), 7)]
    refusal, rows = world["archived"]
    assert refusal["source"] == "dataforseo_trends" and refusal["data"]["tasks"][0]["status_code"] == 40501
    assert (rows["source"], rows["meta"], rows["data"]) == ("pytrends", {"keyword": "cricket bat"}, [{"date": "2026-09-27", "cricket bat": 7}])


def test_an_http_error_from_dataforseo_is_saved_as_a_failed_call(world):
    world["dfs"] = (503, "Service Unavailable")
    fetch()  # falls back to pytrends
    failed = world["archived"][0]
    assert failed["source"] == "dataforseo_trends" and failed["meta"]["status"] == "failed" and failed["data"]["http_status"] == 503


def test_a_pytrends_failure_is_saved_too_and_still_raises(world, monkeypatch):
    monkeypatch.setattr(settings, "market_trend_providers", "pytrends")
    world["pytrends_error"] = "Google said sorry"
    with pytest.raises(gt.TrendFetchError):
        fetch()
    (saved,) = world["archived"]
    assert saved["source"] == "pytrends" and saved["meta"] == {"keyword": "cricket bat", "status": "failed"}
    assert "Google said sorry" in saved["data"]["error"] and "password" not in json.dumps(saved)
