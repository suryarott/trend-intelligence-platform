"""A product's Flipkart id, its FSN (migration 0108): set on the product form (POST/PATCH /products) or as a catalog column ("FSN" in a
Seller Hub export), kept in upper case, and refused when it is not Flipkart's 16-character id (a wrong id would never match)."""

import httpx
import pytest
from pydantic import ValidationError

from app.auth.session import issue_app_token
from app.catalog_fields import clean_fsn
from app.routers import products as products_router
from app.routers.products import ProductCreateRequest, ProductUpdateRequest
from app.tasks import catalog as catalog_task

FSN = "KTAGZ7YQH8XJ2MPA"


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """No LLM calls and no Celery broker in tests."""

    class _NoLLM:
        async def extract_attributes(self, text):
            raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: _NoLLM())
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)
    monkeypatch.setattr(products_router, "_trigger_client_graph_rebuild", lambda org: None)


def test_an_fsn_is_flipkarts_16_character_id_in_upper_case():
    assert clean_fsn(f"  {FSN.lower()} ") == FSN
    assert clean_fsn("") is None and clean_fsn(None) is None
    for bad in ("KTAGZ7YQH8XJ2MP", "KTAGZ7YQH8XJ2MPAB", "KTAG-7YQH8XJ2MPA", "B0CXYZ1234"):
        with pytest.raises(ValueError):
            clean_fsn(bad)
    assert ProductCreateRequest(name="x", flipkart_fsn=FSN.lower()).flipkart_fsn == FSN
    with pytest.raises(ValidationError):
        ProductUpdateRequest(flipkart_fsn="not-an-fsn")
    assert ProductUpdateRequest(flipkart_fsn=None).flipkart_fsn is None  # clearing it is allowed


async def test_the_product_form_sets_changes_and_clears_an_fsn(admin_conn, make_org, asgi_app):
    org = await make_org()
    user = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_manager'), 'fsn@example.com') RETURNING id",
        org)
    headers = {"Authorization": f"Bearer {issue_app_token(user, org, 'client_manager')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        created = await client.post("/products", json={"name": "Cotton Kurta", "flipkart_fsn": FSN}, headers=headers)
        assert created.status_code == 201 and created.json()["flipkart_fsn"] == FSN
        pid = created.json()["id"]
        other = "KTAGAAAABBBBCCCC"
        assert (await client.patch(f"/products/{pid}", json={"flipkart_fsn": other.lower()}, headers=headers)).json()["flipkart_fsn"] == other
        assert (await client.patch(f"/products/{pid}", json={"name": "Kurta 2"}, headers=headers)).json()["flipkart_fsn"] == other
        assert (await client.patch(f"/products/{pid}", json={"flipkart_fsn": None}, headers=headers)).json()["flipkart_fsn"] is None
        assert (await client.patch(f"/products/{pid}", json={"flipkart_fsn": "short"}, headers=headers)).status_code == 422


async def test_the_catalog_reads_an_fsn_column(admin_conn, make_org):
    org_id = await make_org()

    async def upload(csv_text):
        upload_id = await admin_conn.fetchval(
            "INSERT INTO catalog_uploads (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org_id)
        await catalog_task._parse_catalog_csv(str(upload_id), str(org_id), csv_text)
        row = await admin_conn.fetchrow("SELECT * FROM catalog_uploads WHERE id = $1", upload_id)
        fsns = {r["sku"]: r["flipkart_fsn"] for r in await admin_conn.fetch("SELECT sku, flipkart_fsn FROM products WHERE organization_id = $1", org_id)}
        return row, fsns

    try:
        row, fsns = await upload(f"Product Name,SKU,FSN\nKurta,KT-1,{FSN.lower()}\nSaree,SR-1,\nBad,BD-1,nope\n")
        assert row["success_count"] == 2 and row["error_count"] == 1 and "16-character" in row["errors"]
        assert fsns == {"KT-1": FSN, "SR-1": None}
        row, fsns = await upload("name,sku,flipkart_fsn\nKurta,KT-1,\nSaree,SR-1,SAREAAAABBBBCCCC\n")  # a blank keeps the old FSN
        assert row["success_count"] == 2 and fsns == {"KT-1": FSN, "SR-1": "SAREAAAABBBBCCCC"}
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)
