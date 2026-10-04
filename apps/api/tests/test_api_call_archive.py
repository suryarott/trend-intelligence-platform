"""Every call the API service makes to an outside service leaves a record in the raw archive
(S3): LLM calls, Shopify order pages, DataForSEO answers including refusals and the posted
task. The archive is faked here (what would be written is captured); secrets must never
appear in it."""

import json
from types import SimpleNamespace

import httpx
import pytest

from app import llm
from app.config import settings
from app.connectors import dataforseo_merchant as merchant
from app.connectors import dataforseo_trends as trends
from app.connectors import shopify_app

KEY = "super-secret-key-123"


@pytest.fixture
def saved(monkeypatch):
    """Capture archive() calls made by each module that saves API data."""
    calls = []

    async def capture(kind, source, data, **meta):
        calls.append({"kind": kind, "source": source, "data": data, "meta": meta})

    for module in (llm, merchant, trends, shopify_app):
        monkeypatch.setattr(module, "archive", capture)
    return calls


def gemini_reply(args):
    return (200, {"candidates": [{"content": {"role": "model", "parts": [{"functionCall": {"name": "novelty_score", "args": args}}]}}]})


@pytest.fixture
def http(monkeypatch):
    """Route every httpx.AsyncClient the LLM clients create to a scripted answer per host."""
    script = {"generativelanguage.googleapis.com": [], "openrouter.ai": []}

    def handler(request: httpx.Request) -> httpx.Response:
        status, body = script[request.url.host].pop(0)
        return httpx.Response(status, json=body)

    async def no_sleep(_):
        return None

    real = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(llm.asyncio, "sleep", no_sleep)
    return script


# --- LLM calls -----------------------------------------------------------------------------


async def test_a_gemini_call_is_saved_with_its_prompt_answer_and_timing_but_never_the_key(saved, http):
    http["generativelanguage.googleapis.com"] = [gemini_reply({"novelty": 0.4})]
    assert await llm.GeminiLLMClient(api_key=KEY).score_novelty("pickleball") == 0.4
    (call,) = saved
    assert (call["kind"], call["source"]) == ("api", "llm_gemini")
    data = call["data"]
    assert data["model"] == settings.gemini_model and data["call"] == "novelty_score" and data["response"] == {"novelty": 0.4}
    assert "pickleball" in data["prompt"] and data["latency_ms"] >= 0 and "error" not in data
    assert KEY not in json.dumps(call)


async def test_a_failed_llm_call_is_saved_too_and_still_raises(saved, http):
    http["generativelanguage.googleapis.com"] = [(400, {"error": {"message": "bad request"}})]
    with pytest.raises(RuntimeError, match="Gemini request failed"):
        await llm.GeminiLLMClient(api_key=KEY).score_novelty("x")
    (call,) = saved
    assert call["source"] == "llm_gemini" and "400" in call["data"]["error"] and "response" not in call["data"]


async def test_when_gemini_fails_both_the_failed_call_and_the_openrouter_answer_are_saved(saved, http, monkeypatch):
    import json as _json

    monkeypatch.setattr(settings, "llm_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_api_key", KEY)
    monkeypatch.setattr(settings, "openrouter_api_key", KEY)
    monkeypatch.setattr(llm, "_client", None)
    http["generativelanguage.googleapis.com"] = [(500, {"error": {"message": "down"}})] * 3
    http["openrouter.ai"] = [(200, {"choices": [{"message": {"tool_calls": [{"function": {"name": "novelty_score", "arguments": _json.dumps({"novelty": 0.9})}}]}}]})]
    try:
        assert await llm.get_llm_client().score_novelty("x") == 0.9
    finally:
        monkeypatch.setattr(llm, "_client", None)
    assert [c["source"] for c in saved] == ["llm_gemini", "llm_openrouter"]
    assert "error" in saved[0]["data"] and saved[1]["data"]["response"] == {"novelty": 0.9}


async def test_an_anthropic_call_is_saved(saved, monkeypatch):
    class FakeMessages:
        async def create(self, **kwargs):
            block = SimpleNamespace(type="tool_use", name="classification", input={"labels": ["outdoor"], "confidence": 0.8})
            return SimpleNamespace(content=[block], model_dump=lambda mode="json": {"content": [{"type": "tool_use", "input": block.input}]})

    monkeypatch.setattr(llm.anthropic, "AsyncAnthropic", lambda api_key: SimpleNamespace(messages=FakeMessages()))
    result = await llm.AnthropicLLMClient(api_key=KEY).classify("camping tent", ["outdoor", "home"])
    assert result.labels == ["outdoor"]
    (call,) = saved
    assert call["source"] == "llm_anthropic" and call["data"]["call"] == "classification"
    assert call["data"]["response"]["content"][0]["input"]["labels"] == ["outdoor"]
    assert KEY not in json.dumps(call)


# --- Shopify ---------------------------------------------------------------------------------


async def test_shopify_order_pages_are_saved_but_the_token_exchange_is_not(saved, monkeypatch):
    monkeypatch.setattr(settings, "shopify_app_client_id", "id")
    monkeypatch.setattr(settings, "shopify_app_client_secret", "secret")
    monkeypatch.setattr(settings, "shopify_app_redirect_url", "https://example.com/callback")
    page = {"data": {"orders": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "edges": [{"node": {
        "id": "gid://shopify/Order/1", "createdAt": "2026-10-01T10:00:00Z", "cancelledAt": None, "test": False,
        "lineItems": {"edges": [{"node": {"id": "gid://shopify/LineItem/9", "sku": "SKU-1", "quantity": 2,
                                          "originalUnitPriceSet": {"shopMoney": {"amount": "10.0"}}, "totalDiscountSet": {"shopMoney": {"amount": "0"}}}}]},
    }}]}}}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/oauth/access_token"):
            return httpx.Response(200, json={"access_token": "shpat_SECRET", "expires_in": 3600, "refresh_token": "shprt_SECRET"})
        return httpx.Response(200, json=page)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await shopify_app.exchange_code("my-store.myshopify.com", "code", client)
        assert saved == []  # an OAuth answer carries tokens: never archived
        rows = await shopify_app.fetch_orders("my-store.myshopify.com", "shpat_SECRET", client=client)
    assert len(rows) == 1
    (call,) = saved
    assert (call["source"], call["meta"]) == ("shopify_orders", {"shop": "my-store.myshopify.com"})
    assert call["data"] == page and "shpat_SECRET" not in json.dumps(call)


# --- DataForSEO ---------------------------------------------------------------------------------


@pytest.fixture
def dfs_creds(monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_login", "login")
    monkeypatch.setattr(settings, "dataforseo_password", "password")


async def test_a_merchant_task_is_saved_when_posted_and_when_it_fails(saved, dfs_creds):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/task_post"):
            return httpx.Response(200, json={"status_code": 20000, "tasks": [{"id": "t1", "status_code": 20100, "cost": 0.002}]})
        return httpx.Response(200, json={"status_code": 20000, "tasks": [{"id": "t1", "status_code": 40501, "status_message": "Invalid Field"}]})

    api = merchant.MerchantAPI(httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    posted = await api.search_offers("cricket bat", 2840, "en")
    assert posted.task_id == "t1"
    assert (saved[0]["source"], saved[0]["meta"]["request"]["keyword"], saved[0]["data"]["tasks"][0]["cost"]) == ("dataforseo_merchant_products_post", "cricket bat", 0.002)
    result = await api.get_task("products", "t1")
    assert result.state == "error"
    assert (saved[1]["source"], saved[1]["meta"]) == ("dataforseo_merchant_products", {"task_id": "t1", "status": "failed"})
    assert "Basic" not in json.dumps(saved)  # the login never travels into the archive


async def test_a_refused_merchant_request_is_saved(saved, dfs_creds):
    api = merchant.MerchantAPI(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(402, text="Payment Required"))))
    with pytest.raises(merchant.MerchantAPIError):
        await api.search_offers("cricket bat", 2840, "en")
    assert saved[0]["source"] == "dataforseo_merchant_error" and saved[0]["data"]["http_status"] == 402


async def test_a_trends_answer_is_saved_even_when_dataforseo_refuses_it(saved, dfs_creds):
    refused = {"status_code": 20000, "tasks": [{"status_code": 40501, "status_message": "Invalid Field: 'time_range'."}]}
    api = trends.TrendsAPI(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=refused))))
    with pytest.raises(trends.TrendsAPIError):
        await api.explore(["dog bed"], 2840, "past_12_months")
    assert saved[0]["source"] == "dataforseo_trends" and saved[0]["data"] == refused

    saved.clear()
    api = trends.TrendsAPI(httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500, text="boom"))))
    with pytest.raises(trends.TrendsAPIError):
        await api.explore(["dog bed"], 2840, "past_12_months")
    assert saved[0]["meta"] == {"status": "failed"} and saved[0]["data"]["http_status"] == 500
