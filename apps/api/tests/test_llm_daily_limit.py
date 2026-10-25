"""The daily limit on hosted model calls (app/llm.py::_check_daily_limit, readiness report M7): past LLM_DAILY_CALL_LIMIT a call is
refused before it is made, the admins are told once a day, Ollama is not counted, and a Redis outage lets calls through."""

import pytest

from app import llm
from app.config import settings


@pytest.fixture
def day(monkeypatch):
    """A fake day's counter and a record of the 'limit reached' rows written; limit 3."""
    state = {"count": 0, "recorded": [], "calls": 0}

    async def count():
        state["count"] += 1
        return state["count"]

    async def record(limit):
        state["recorded"].append(limit)

    monkeypatch.setattr(settings, "llm_daily_call_limit", 3)
    monkeypatch.setattr(llm, "_count_call", count)
    monkeypatch.setattr(llm, "_record_limit_reached", record)
    return state


def _client(provider, state):
    class Client:
        _model = "m"

        @llm._archived(provider)
        async def _tool_call(self, name, description, parameters, prompt, max_tokens):
            state["calls"] += 1
            return {"title": "ok"}

    return Client()


@pytest.fixture(autouse=True)
def no_archive(monkeypatch):
    async def archive(*args, **kwargs):
        return None

    monkeypatch.setattr(llm, "archive", archive)


async def test_calls_past_the_limit_are_refused_before_they_are_made_and_reported_once(day):
    client = _client("gemini", day)
    for _ in range(3):
        assert await client._tool_call("t", "", {}, "p", 10) == {"title": "ok"}
    for _ in range(2):
        with pytest.raises(llm.LLMDailyLimitReached):
            await client._tool_call("t", "", {}, "p", 10)
    assert day["calls"] == 3  # the refused ones never reached the provider
    assert day["recorded"] == [3]  # one alert row, on the first refusal


async def test_the_openrouter_backup_counts_too_but_ollama_does_not(day):
    day["count"] = 3  # the limit is already used up
    with pytest.raises(llm.LLMDailyLimitReached):
        await _client("openrouter", day)._tool_call("t", "", {}, "p", 10)
    assert await _client("ollama", day)._tool_call("t", "", {}, "p", 10) == {"title": "ok"}


async def test_zero_means_no_limit_and_nothing_is_counted(day, monkeypatch):
    monkeypatch.setattr(settings, "llm_daily_call_limit", 0)
    for _ in range(10):
        await _client("gemini", day)._tool_call("t", "", {}, "p", 10)
    assert (day["calls"], day["count"]) == (10, 0)


async def test_a_redis_outage_lets_the_call_through(day, monkeypatch):
    async def down():
        raise ConnectionError("redis down")

    monkeypatch.setattr(llm, "_count_call", down)
    assert await _client("gemini", day)._tool_call("t", "", {}, "p", 10) == {"title": "ok"}


def test_the_alert_wording_is_read_as_a_skipped_paid_call():
    from app.batch_alerts import classify_run

    message = "LLM daily call budget used up: 2000 hosted model calls today (LLM_DAILY_CALL_LIMIT). Model steps are skipped until 00:00 UTC."
    assert classify_run("failed", message, None) == ("paid_skipped", message)
