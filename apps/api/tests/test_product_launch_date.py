"""A product's launch date (migration 0105): set on the product form (POST/PATCH /products) or as a catalog column, read in the
market's own date order when a file cannot show it (05/10/2026 is 5 October in India, May 10 in the US), and kept within a
sensible range."""

from datetime import date, timedelta

import httpx
import pytest
from pydantic import ValidationError

from app.auth.session import issue_app_token
from app.catalog_fields import check_launch_date
from app.config import settings
from app.routers import products as products_router
from app.routers.products import ProductCreateRequest, ProductUpdateRequest
from app.sales_fields import resolve_day_first
from app.tasks import catalog as catalog_task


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


def test_an_ambiguous_file_follows_the_market_and_a_telling_one_follows_itself():
    ambiguous = ["05/10/2026", "01/02/2026"]
    assert resolve_day_first(ambiguous, "IN") is True
    assert resolve_day_first(ambiguous, "US") is False
    assert resolve_day_first(["25/10/2026", ""], "US") is True  # a day above 12 first: day-first, whatever the market
    assert resolve_day_first(["10/25/2026"], "IN") is False  # a day above 12 second: month-first
    assert resolve_day_first(["2026-10-05"], "IN") is True  # ISO dates say nothing about slash order


def test_launch_dates_are_kept_within_a_sensible_range():
    today = date(2026, 11, 26)
    assert check_launch_date(None, today) is None
    assert check_launch_date(date(2019, 3, 1), today) == date(2019, 3, 1)
    assert check_launch_date(today + timedelta(days=730), today) == today + timedelta(days=730)  # announced, not on sale yet
    for bad in (date(1999, 12, 31), today + timedelta(days=731)):
        with pytest.raises(ValueError):
            check_launch_date(bad, today)
    with pytest.raises(ValidationError):
        ProductCreateRequest(name="x", launch_date="1990-01-01")
    with pytest.raises(ValidationError):
        ProductUpdateRequest(launch_date="2999-01-01")
    assert ProductUpdateRequest(launch_date=None).launch_date is None  # clearing it is allowed


async def test_the_product_form_sets_changes_and_clears_a_launch_date(admin_conn, make_org, asgi_app):
    org = await make_org()
    user = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_manager'), 'launch@example.com') RETURNING id",
        org)
    headers = {"Authorization": f"Bearer {issue_app_token(user, org, 'client_manager')}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        created = await client.post("/products", json={"name": "Trail Vest", "launch_date": "2026-03-02"}, headers=headers)
        assert created.status_code == 201 and created.json()["launch_date"] == "2026-03-02"
        pid = created.json()["id"]
        assert (await client.patch(f"/products/{pid}", json={"launch_date": "2026-04-06"}, headers=headers)).json()["launch_date"] == "2026-04-06"
        assert (await client.patch(f"/products/{pid}", json={"name": "Trail Vest 2"}, headers=headers)).json()["launch_date"] == "2026-04-06"
        assert (await client.patch(f"/products/{pid}", json={"launch_date": None}, headers=headers)).json()["launch_date"] is None
        assert (await client.patch(f"/products/{pid}", json={"launch_date": "1980-01-01"}, headers=headers)).status_code == 422


async def _import(admin_conn, org_id, csv_text):
    upload_id = await admin_conn.fetchval(
        "INSERT INTO catalog_uploads (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org_id)
    await catalog_task._parse_catalog_csv(str(upload_id), str(org_id), csv_text)
    upload = await admin_conn.fetchrow("SELECT * FROM catalog_uploads WHERE id = $1", upload_id)
    dates = {r["sku"]: r["launch_date"] for r in await admin_conn.fetch(
        "SELECT sku, launch_date FROM products WHERE organization_id = $1", org_id)}
    return upload, dates


@pytest.mark.parametrize("market, expected", [("IN", date(2026, 10, 5)), ("US", date(2026, 5, 10))])
async def test_the_catalog_reads_a_launch_column_in_the_markets_date_order(admin_conn, make_org, monkeypatch, market, expected):
    monkeypatch.setattr(settings, "market", market)
    org_id = await make_org()
    try:
        upload, dates = await _import(admin_conn, org_id,
            "Product Name,SKU,Listing Date\n"
            "Kurta,KT-1,05/10/2026\n"
            "Saree,SR-1,2026-01-15\n"
            "Dupatta,DP-1,\n"
            "Bad,BD-1,someday\n")
        assert upload["success_count"] == 3 and upload["error_count"] == 1
        assert "launch date 'someday'" in upload["errors"]
        assert dates == {"KT-1": expected, "SR-1": date(2026, 1, 15), "DP-1": None}

        # Re-upload by SKU: a given date replaces the old one, a blank keeps it.
        upload, dates = await _import(admin_conn, org_id, "name,sku,launch_date\nKurta,KT-1,\nSaree,SR-1,2026-02-01\n")
        assert upload["success_count"] == 2
        assert dates["KT-1"] == expected and dates["SR-1"] == date(2026, 2, 1)
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)
