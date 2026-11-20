"""A client picks a product's category on its page (PATCH /products/{id}): only one of CATEGORY_TAXONOMY is taken, since trend
matching compares it to the trends' categories; the seller's own label (attributes.client_category) is left as it was."""

import json

import httpx
import pytest
from pydantic import ValidationError

from app.auth.session import issue_app_token
from app.llm import CATEGORY_TAXONOMY
from app.routers import products as products_router
from app.routers.products import ProductUpdateRequest


def test_only_a_taxonomy_category_or_none_is_accepted():
    assert len(CATEGORY_TAXONOMY) == 11
    for category in CATEGORY_TAXONOMY + [None]:
        assert ProductUpdateRequest(category=category).category == category
    for bad in ("Apparel", "running gear", ""):
        with pytest.raises(ValidationError):
            ProductUpdateRequest(category=bad)


async def test_patching_the_category_keeps_the_sellers_own_label(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(products_router, "_trigger_client_graph_rebuild", lambda org: None)  # queues a task: no Redis in CI
    org = await make_org()
    user = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_manager'), 'cat@example.com') RETURNING id",
        org)
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, category, attributes) VALUES ($1, 'Trail Vest', 'csv', 'active', 'outdoor', $2::jsonb) RETURNING id",
        org, json.dumps({"client_category": "Running Gear"}))
    headers = {"Authorization": f"Bearer {issue_app_token(user, org, 'client_manager')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        bad = await client.patch(f"/products/{pid}", json={"category": "Running Gear"}, headers=headers)
        assert bad.status_code == 422
        ok = await client.patch(f"/products/{pid}", json={"category": "apparel"}, headers=headers)
        assert ok.status_code == 200 and ok.json()["category"] == "apparel"
    row = await admin_conn.fetchrow("SELECT category, attributes FROM products WHERE id = $1", pid)
    attributes = row["attributes"] if isinstance(row["attributes"], dict) else json.loads(row["attributes"])
    assert row["category"] == "apparel" and attributes["client_category"] == "Running Gear"
