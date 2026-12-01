"""A product's search phrase (app/search_phrase.py): the AI writes one even when the product has no description, a client
editor can replace it on the product page (PATCH /products/{id}), and a catalog re-upload keeps the client's phrase."""

import json

import httpx
import pytest
from pydantic import ValidationError

from app.auth.session import issue_app_token
from app.routers import products as products_router
from app.routers.products import ProductUpdateRequest
from app.search_phrase import check_client_phrase, keep_client_phrase, phrase_of, with_client_phrase
from app.tasks import catalog as catalog_task


class _FakeLLM:
    """Answers like extract_attributes, recording what it was asked."""

    def __init__(self):
        self.texts = []

    async def extract_attributes(self, text):
        self.texts.append(text)
        return {"category": ["footwear"], "tags": ["slide"], "search_query": ["recovery slide"]}


@pytest.fixture
def llm(monkeypatch):
    fake = _FakeLLM()
    monkeypatch.setattr(products_router, "get_llm_client", lambda: fake)
    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: fake)
    monkeypatch.setattr(products_router, "_trigger_client_graph_rebuild", lambda org: None)  # queues a task: no Redis in CI
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)  # the catalog task queues it too
    return fake


def test_the_stored_phrase_wins_and_the_name_is_the_fallback():
    assert phrase_of("Acme X200 Slide", {"search_query": ["recovery slide"]}) == "recovery slide"
    assert phrase_of("Acme  X200 Slide", None) == "acme x200 slide"
    assert phrase_of("Acme X200 Slide", {"search_query": []}) == "acme x200 slide"


def test_a_client_phrase_is_cleaned_and_bounded():
    assert check_client_phrase("  Recovery-Slide  ") == "recovery slide"
    assert check_client_phrase("USBC cable") == "usb c cable"
    for bad in ("", "  ", "---", None, "a b c d e f g", "x" * 81):
        with pytest.raises(ValueError):
            check_client_phrase(bad)
    with pytest.raises(ValidationError):
        ProductUpdateRequest(search_phrase="!!!")


def test_a_client_phrase_survives_a_fresh_extraction_and_an_ai_one_does_not():
    mine = with_client_phrase({"tags": ["old"]}, "recovery slide sandal")
    assert mine == {"tags": ["old"], "search_query": ["recovery slide sandal"], "search_query_by": "client"}
    fresh = {"tags": ["new"], "search_query": ["slide"]}
    assert keep_client_phrase(mine, fresh) == {"tags": ["new"], "search_query": ["recovery slide sandal"], "search_query_by": "client"}
    assert keep_client_phrase({"search_query": ["old ai phrase"]}, fresh) == fresh
    assert keep_client_phrase(None, fresh) == fresh


async def _editor(admin_conn, org, email):
    user = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_manager'), $2) RETURNING id",
        org, email)
    return {"Authorization": f"Bearer {issue_app_token(user, org, 'client_manager')}"}


async def test_a_product_with_no_description_gets_an_ai_phrase_and_the_client_can_replace_it(admin_conn, make_org, asgi_app, llm):
    org = await make_org()
    headers = await _editor(admin_conn, org, "phrase@example.com")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        created = await client.post("/products", json={"name": "Acme X200 Recovery Slide Black"}, headers=headers)
        assert created.status_code == 201
        assert llm.texts == ["Acme X200 Recovery Slide Black"]  # asked with the name alone
        assert created.json()["search_phrase"] == "recovery slide"
        pid = created.json()["id"]

        edited = await client.patch(f"/products/{pid}", json={"search_phrase": "Recovery Slide Sandal"}, headers=headers)
        assert edited.status_code == 200 and edited.json()["search_phrase"] == "recovery slide sandal"
        assert edited.json()["category"] == "footwear"  # the rest of the extraction is untouched
        assert (await client.patch(f"/products/{pid}", json={"search_phrase": "  "}, headers=headers)).status_code == 422
        assert (await client.patch(f"/products/{pid}", json={"search_phrase": None}, headers=headers)).status_code == 422
    row = await admin_conn.fetchval("SELECT attributes FROM products WHERE id = $1", pid)
    attributes = row if isinstance(row, dict) else json.loads(row)
    assert attributes["search_query"] == ["recovery slide sandal"] and attributes["search_query_by"] == "client"


async def test_a_catalog_reupload_keeps_the_clients_phrase(admin_conn, make_org, llm):
    org = await make_org()
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, sku, attributes) VALUES ($1, 'Slide', 'csv', 'active', 'SL-1', $2::jsonb) RETURNING id",
        org, json.dumps(with_client_phrase(None, "recovery slide sandal")))
    upload_id = await admin_conn.fetchval(
        "INSERT INTO catalog_uploads (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org)
    try:
        await catalog_task._parse_catalog_csv(str(upload_id), str(org), "name,sku\nSlide v2,SL-1\n")
        row = await admin_conn.fetchval("SELECT attributes FROM products WHERE id = $1", pid)
        attributes = row if isinstance(row, dict) else json.loads(row)
        assert attributes["search_query"] == ["recovery slide sandal"] and attributes["tags"] == ["slide"]
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org)
