"""Gemini LLM connector: same six methods as the OpenRouter client, different transport.
The Gemini API is mocked (no network, no spend)."""

import httpx
import pytest

from app import llm
from app.config import settings

KEY = "test-key-not-real"


@pytest.fixture
def api(monkeypatch):
    """Replace the HTTP layer; `api["replies"]` is the queue of responses, `api["requests"]` what was sent."""
    state = {"replies": [], "requests": [], "sleeps": []}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        state["requests"].append({"url": str(request.url), "headers": dict(request.headers), "body": json.loads(request.content)})
        status, body = state["replies"].pop(0)
        return httpx.Response(status, json=body)

    async def sleep(seconds):
        state["sleeps"].append(seconds)

    real = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(llm.asyncio, "sleep", sleep)
    monkeypatch.setattr(settings, "gemini_model", "gemini-3.8-flash")
    monkeypatch.setattr(settings, "gemini_thinking_budget", 0)
    return state


def call(name, args):
    return (200, {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": name, "args": args}}]}}]})


def prose():
    return (200, {"candidates": [{"content": {"role": "model", "parts": [{"text": "Sure! Here you go."}]}}]})


async def test_a_forced_function_call_is_sent_and_its_arguments_come_back(api):
    api["replies"] = [call("classification", {"labels": ["outdoor"], "confidence": 0.9})]
    result = await llm.GeminiLLMClient(api_key=KEY).classify("camping tent", ["outdoor", "home"])
    assert result == llm.ClassificationResult(labels=["outdoor"], confidence=0.9)

    sent = api["requests"][0]
    assert sent["url"] == "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.8-flash:generateContent"
    assert sent["headers"]["x-goog-api-key"] == KEY and KEY not in sent["url"]  # the key travels in a header, never in the URL
    cfg = sent["body"]["toolConfig"]["functionCallingConfig"]
    assert cfg == {"mode": "ANY", "allowedFunctionNames": ["classification"]}
    assert sent["body"]["generationConfig"]["thinkingConfig"] == {"thinkingBudget": 0}
    enum = sent["body"]["tools"][0]["functionDeclarations"][0]["parameters"]["properties"]["labels"]["items"]["enum"]
    assert enum == ["outdoor", "home"]


async def test_all_six_methods_work_through_the_one_transport(api):
    api["replies"] = [
        call("canonical_title", {"title": "Run Club Culture"}),
        call("product_attributes", {"category": "outdoor", "tags": ["tent"], "use_case": [], "material": [], "occasion": [],
                                    "target_activity": ["camping"], "style_tags": [], "search_query": " Camping Tent "}),
        call("audience_description", {"description": "Active-lifestyle consumers, 25-40, US"}),
        call("novelty_score", {"novelty": 0.3}),
        call("explanation", {"why_matched": "Because.", "risks": ["One"], "suggested_next_step": "Order."}),
    ]
    client = llm.GeminiLLMClient(api_key=KEY)
    assert await client.canonicalize("run clubs") == "Run Club Culture"
    attrs = await client.extract_attributes("tent")
    assert attrs["category"] == ["outdoor"] and attrs["search_query"] == ["camping tent"]
    assert await client.infer_audience_description("x") == "Active-lifestyle consumers, 25-40, US"
    assert await client.score_novelty("x") == 0.3
    assert (await client.generate_explanation({"a": 1})).risks == ["One"]


async def test_a_rate_limit_is_retried_with_a_pause_then_succeeds(api):
    api["replies"] = [(429, {"error": {"message": "slow down"}}), call("novelty_score", {"novelty": 0.6})]
    assert await llm.GeminiLLMClient(api_key=KEY).score_novelty("x") == 0.6
    assert api["sleeps"] == [2] and len(api["requests"]) == 2


async def test_an_answer_in_prose_is_retried_with_a_tool_only_instruction(api):
    api["replies"] = [prose(), call("novelty_score", {"novelty": 0.1})]
    assert await llm.GeminiLLMClient(api_key=KEY).score_novelty("x") == 0.1
    assert "systemInstruction" not in api["requests"][0]["body"]
    assert "ONLY by calling" in api["requests"][1]["body"]["systemInstruction"]["parts"][0]["text"]


async def test_hard_failures_raise_instead_of_returning_made_up_data(api):
    api["replies"] = [(400, {"error": {"message": "bad request"}})]
    with pytest.raises(RuntimeError, match="Gemini request failed: 400"):
        await llm.GeminiLLMClient(api_key=KEY).score_novelty("x")

    api["replies"] = [prose(), prose(), prose()]  # three attempts, then it gives up
    with pytest.raises(RuntimeError, match="did not include the expected 'novelty_score'"):
        await llm.GeminiLLMClient(api_key=KEY).score_novelty("x")

    api["replies"] = [call("classification", {"labels": ["not_in_taxonomy"], "confidence": 1})]
    with pytest.raises(RuntimeError, match="Gemini classification returned no labels"):  # not "OpenRouter ..."
        await llm.GeminiLLMClient(api_key=KEY).classify("x", ["outdoor"])


def test_the_provider_switch_needs_a_key_and_selects_the_gemini_client(monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        llm.GeminiLLMClient()

    monkeypatch.setattr(settings, "gemini_api_key", KEY)
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(llm, "_client", None)
    try:
        assert isinstance(llm.get_llm_client(), llm.GeminiLLMClient)
    finally:
        monkeypatch.setattr(llm, "_client", None)
