"""Catalog CSV (SKU, category, image_url; re-upload updates by SKU) and
sales CSV (re-uploads replace days instead of double-counting; unmatched
SKUs link once the product exists)."""

import json
import uuid

import pytest

from decimal import Decimal

from app.catalog_fields import (
    clean_count,
    clean_image_url,
    clean_lead_time_days,
    clean_price,
    clean_rate,
    clean_sku,
    split_category,
)
from app.tasks import catalog as catalog_task
from app.tasks import sales as sales_task


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """No LLM calls and no Celery broker in tests."""

    class _NoLLM:
        async def extract_attributes(self, text):
            raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: _NoLLM())
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)


def test_field_rules():
    assert clean_sku("  AB-1 ") == "AB-1" and clean_sku("") is None
    assert clean_image_url("https://cdn.example.org/a.jpg") == "https://cdn.example.org/a.jpg"
    for bad in ("javascript:alert(1)", "data:image/png;base64,xx", "ftp://x/y", "not a url"):
        with pytest.raises(ValueError):
            clean_image_url(bad)
    assert split_category("footwear") == ("footwear", None)
    assert split_category("Beauty & Personal Care") == ("beauty_personal_care", None)
    assert split_category("Pet Supplies") == ("pet_supplies", None) and split_category("Pets") == ("pet_supplies", None)
    assert split_category("Home & Kitchen") == ("home", None)
    assert split_category("Men's Trail") == (None, "Men's Trail")


async def _upload(admin_conn, table, org_id, csv_text, fn):
    upload_id = await admin_conn.fetchval(
        f"INSERT INTO {table} (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org_id)
    await fn(str(upload_id), str(org_id), csv_text)
    return await admin_conn.fetchrow(f"SELECT * FROM {table} WHERE id = $1", upload_id)


async def test_catalog_csv_sku_category_image_and_update_by_sku(admin_conn, make_org):
    org_id = await make_org()
    try:
        first = await _upload(admin_conn, "catalog_uploads", org_id,
            "name,description,sku,category,image_url\n"
            "Trail Runner,Grippy trail shoe,TR-1,footwear,https://cdn.example.org/tr1.jpg\n"
            "Serum,Vitamin C serum,SR-1,Face Serums,\n"
            "Bad,Has a bad image,BD-1,,javascript:alert(1)\n"
            "Dupe,Same SKU twice,TR-1,,\n",
            catalog_task._parse_catalog_csv)
        assert first["success_count"] == 2 and first["error_count"] == 2
        rows = {r["sku"]: r for r in await admin_conn.fetch(
            "SELECT sku, name, category, image_url, attributes FROM products WHERE organization_id = $1", org_id)}
        assert set(rows) == {"TR-1", "SR-1"}
        assert rows["TR-1"]["category"] == "footwear" and rows["TR-1"]["image_url"] == "https://cdn.example.org/tr1.jpg"
        assert '"client_category": "Face Serums"' in rows["SR-1"]["attributes"]

        # Re-upload: same SKU updates the product; no duplicate.
        second = await _upload(admin_conn, "catalog_uploads", org_id,
            "name,description,sku\nTrail Runner 2,Updated description,TR-1\n", catalog_task._parse_catalog_csv)
        assert second["success_count"] == 1
        names = await admin_conn.fetch("SELECT name, image_url FROM products WHERE organization_id = $1 AND sku = 'TR-1'", org_id)
        assert [(n["name"], n["image_url"]) for n in names] == [("Trail Runner 2", "https://cdn.example.org/tr1.jpg")]
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_sales_reupload_replaces_days_and_links_later_products(admin_conn, make_org):
    org_id = await make_org()
    try:
        csv1 = ("date,sku,units_sold,revenue\n"
                "2026-09-01,S-1,5,50\n"
                "2026-09-01,S-1,2,20\n"   # same day+SKU: summed within the file
                "2026-09-02,S-1,4,40\n"
                "2026-09-02,NEW-9,3,30\n")
        up = await _upload(admin_conn, "sales_uploads", org_id, csv1, sales_task._parse_sales_csv)
        assert up["status"] == "completed" and up["success_count"] == 4
        assert "NEW-9" in str(up["errors"])  # one aggregated "unmatched SKUs" warning

        # Overlapping re-upload with a corrected figure for 09-02.
        csv2 = "date,sku,units_sold\n2026-09-02,S-1,6\n2026-09-03,S-1,1\n"
        await _upload(admin_conn, "sales_uploads", org_id, csv2, sales_task._parse_sales_csv)
        totals = {str(r["sale_date"]): r["units_sold"] for r in await admin_conn.fetch(
            "SELECT sale_date, units_sold FROM sales_history WHERE organization_id = $1 AND sku = 'S-1'", org_id)}
        assert totals == {"2026-09-01": 7, "2026-09-02": 6, "2026-09-03": 1}  # replaced, not 4+6

        # The product for NEW-9 arrives later; its sales link to it.
        product_id = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source) VALUES ($1, 'New', 'NEW-9', 'manual') RETURNING id",
            org_id)
        from app.db import fresh_worker_session, set_tenant

        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            linked = await sales_task.link_unmatched_sales(db, org_id)
            await db.commit()
        assert linked == 1
        assert await admin_conn.fetchval(
            "SELECT product_id FROM sales_history WHERE organization_id = $1 AND sku = 'NEW-9'", org_id) == product_id
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)


def test_number_fields_accept_spreadsheet_formats_and_reject_bad_ones():
    assert clean_price("$22.00") == Decimal("22.00") and clean_price("1,200.5") == Decimal("1200.50") and clean_price("  ") is None
    assert clean_count("1,200", "stock") == 1200 and clean_rate("45", "rate") == 45.0
    assert [clean_lead_time_days(v) for v in ("21", "21 days", "3 weeks", "2 wks", "")] == [21, 21, 21, 14, None]
    for call in (lambda: clean_price("abc"), lambda: clean_price("-5"), lambda: clean_count("2.5", "stock"),
                 lambda: clean_count("0", "MOQ", minimum=1), lambda: clean_lead_time_days("soon")):
        with pytest.raises(ValueError):
            call()


SHEET = (
    "SKU,Product Name,Category,Description,Price,Current Stock,Avg Wkly Sell-Through,Lead Time,MOQ\n"
    "APX-HK-001,Ceramic Pour-Over Coffee Dripper,Home & Kitchen,V60 style ceramic coffee maker.,$22.00,350,45,21 days,100\n"
    "APX-TA-002,Nylon USB-C Cable (6ft),Tech Accessories,Durable 100W PD cable.,$14.00,\"1,200\",250,2 weeks,1000\n"
    "APX-PS-001,Orthopedic Dog Bed,Pet Supplies,Joint-relief pet sofa.,$65.00,85,15,40 days,50\n"
    "APX-BAD-1,Bad Price,Pet Supplies,Row with a price that is not a number.,abc,10,1,5 days,1\n"
)


async def test_catalog_csv_takes_the_onboarding_sheet_columns_as_written(admin_conn, make_org):
    """The 9 onboarding columns, with the sheet's own header wording, $ and
    thousands separators and "21 days": price + inventory land in one upload,
    a bad row is rejected on its own, and a re-upload updates by SKU."""
    org_id = await make_org()
    try:
        first = await _upload(admin_conn, "catalog_uploads", org_id, SHEET, catalog_task._parse_catalog_csv)
        assert first["status"] == "completed" and first["success_count"] == 3 and first["error_count"] == 1
        assert "price 'abc' is not a number" in first["errors"]

        rows = {r["sku"]: r for r in await admin_conn.fetch(
            "SELECT p.sku, p.name, p.price, p.category, p.attributes, i.current_stock, i.avg_weekly_sell_through, "
            "i.lead_time_days, i.moq, i.safety_stock_days FROM products p LEFT JOIN product_inventory i ON i.product_id = p.id "
            "WHERE p.organization_id = $1", org_id)}
        assert set(rows) == {"APX-HK-001", "APX-TA-002", "APX-PS-001"}  # the bad row is not imported
        hk, ta = rows["APX-HK-001"], rows["APX-TA-002"]
        assert (hk["price"], hk["current_stock"], float(hk["avg_weekly_sell_through"]), hk["lead_time_days"], hk["moq"]) == (Decimal("22.00"), 350, 45.0, 21, 100)
        assert (ta["price"], ta["current_stock"], ta["lead_time_days"], ta["moq"]) == (Decimal("14.00"), 1200, 14, 1000)  # "1,200", "2 weeks"
        assert hk["safety_stock_days"] == 14  # not in the sheet: the platform default
        assert (ta["category"], hk["category"], rows["APX-PS-001"]["category"]) == ("tech_accessories", "home", "pet_supplies")

        # Re-upload: new price and stock update the same product; a blank stock leaves the old one.
        second = await _upload(admin_conn, "catalog_uploads", org_id,
            "SKU,Product Name,Description,Price,Current Stock,Lead Time\n"
            "APX-HK-001,Ceramic Pour-Over Coffee Dripper,V60 style ceramic coffee maker.,$24.50,300,\n", catalog_task._parse_catalog_csv)
        assert second["success_count"] == 1
        again = await admin_conn.fetchrow(
            "SELECT count(*) OVER () n, p.price, i.current_stock, i.lead_time_days FROM products p JOIN product_inventory i ON i.product_id = p.id "
            "WHERE p.organization_id = $1 AND p.sku = 'APX-HK-001'", org_id)
        assert (again["n"], again["price"], again["current_stock"], again["lead_time_days"]) == (1, Decimal("24.50"), 300, 21)
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_catalog_import_extracts_attributes_in_parallel_without_mixing_up_rows(admin_conn, make_org, monkeypatch):
    """The AI call per product is slow, so a CSV runs a few at once (never more
    than the limit); each product still gets its OWN result, and a product whose
    extraction fails is saved with a warning instead of being dropped."""
    import asyncio

    state = {"now": 0, "peak": 0}
    seen = []  # what the upload screen would see while the AI calls are running
    one_query_at_a_time = asyncio.Lock()  # admin_conn is a single connection

    class FakeLLM:
        async def extract_attributes(self, text):
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
            await asyncio.sleep(0.15)
            state["now"] -= 1
            async with one_query_at_a_time:
                seen.append(await admin_conn.fetchrow(
                    "SELECT status, total_rows, success_count FROM catalog_uploads WHERE organization_id = $1", org_id))
            if "Broken" in text:
                raise RuntimeError("model unavailable")
            name = text.split("\n")[0]
            return {"category": ["home"], "tags": [name.lower()], "use_case": []}

    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: FakeLLM())
    org_id = await make_org()
    names = [f"Item {i}" for i in range(9)] + ["Broken one"]
    csv_text = "name,description,sku\n" + "".join(f"{n},About {n},SKU-{i}\n" for i, n in enumerate(names))
    try:
        up = await _upload(admin_conn, "catalog_uploads", org_id, csv_text, catalog_task._parse_catalog_csv)
        assert (up["status"], up["success_count"], up["error_count"]) == ("completed", 10, 0)
        assert 1 < state["peak"] <= catalog_task._EXTRACTION_CONCURRENCY
        # progress was visible while running: "N of 10", counting up
        assert {(s["status"], s["total_rows"]) for s in seen} == {("processing", 10)}
        assert max(s["success_count"] for s in seen) > 0
        rows = {r["name"]: r for r in await admin_conn.fetch(
            "SELECT name, category, tags FROM products WHERE organization_id = $1", org_id)}
        assert len(rows) == 10
        assert all(rows[n]["tags"] == [n.lower()] and rows[n]["category"] == "home" for n in names[:9])  # own result each
        assert rows["Broken one"]["category"] is None and "attribute extraction failed" in up["errors"]
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_a_catalog_upload_that_lands_products_starts_the_analysis_and_one_with_no_products_does_not(admin_conn, make_org, monkeypatch):
    from app.config import settings
    from app.tasks import onboarding

    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)  # a local .env may switch it off
    started = []

    async def fake_start(org_id, trigger, upload_id=None, user_id=None):
        started.append((str(org_id), trigger, upload_id))

    monkeypatch.setattr(onboarding, "start_onboarding_run", fake_start)
    org_id = await make_org()
    try:
        await _upload(admin_conn, "catalog_uploads", org_id, "name,description\n,only a blank name\n", catalog_task._parse_catalog_csv)
        assert started == []
        up = await _upload(admin_conn, "catalog_uploads", org_id, "name,description\nTrail Runner,Light shoe\n", catalog_task._parse_catalog_csv)
        assert started == [(str(org_id), "catalog_upload", up["id"])]
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_an_analysis_that_cannot_start_does_not_fail_the_catalog_import(admin_conn, make_org, monkeypatch):
    from app.config import settings
    from app.tasks import onboarding

    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    async def broker_down(org_id, trigger, upload_id=None, user_id=None):
        raise RuntimeError("redis is down")

    monkeypatch.setattr(onboarding, "start_onboarding_run", broker_down)
    org_id = await make_org()
    try:
        up = await _upload(admin_conn, "catalog_uploads", org_id, "name,description\nTrail Runner,Light shoe\n", catalog_task._parse_catalog_csv)
        assert up["status"] == "completed" and up["success_count"] == 1  # the products are in; only the analysis did not start
        notes = json.loads(up["errors"]) if isinstance(up["errors"], str) else up["errors"]
        assert any(n["severity"] == "warning" and "Analyse again" in n["message"] for n in notes)  # and the client is told
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_the_catalogue_takes_a_supplier_column_and_a_blank_keeps_the_old_one(admin_conn, make_org):
    from app.catalog_fields import clean_supplier

    assert clean_supplier("  Acme   Sports ") == "Acme Sports" and clean_supplier("") is None and clean_supplier(None) is None
    with pytest.raises(ValueError):
        clean_supplier("x" * 121)
    assert catalog_task.canonical_header("Vendor") == "supplier"
    org_id = await make_org()
    try:
        first = await _upload(admin_conn, "catalog_uploads", org_id, "SKU,Product Name,Vendor\nSUP-1,Cork Yoga Mat,Acme Sports\n", catalog_task._parse_catalog_csv)
        assert first["success_count"] == 1
        sql = "SELECT i.supplier FROM products p JOIN product_inventory i ON i.product_id = p.id WHERE p.organization_id = $1 AND p.sku = 'SUP-1'"
        assert await admin_conn.fetchval(sql, org_id) == "Acme Sports"
        await _upload(admin_conn, "catalog_uploads", org_id, "SKU,Product Name,Supplier,Current Stock\nSUP-1,Cork Yoga Mat,,40\n", catalog_task._parse_catalog_csv)
        assert await admin_conn.fetchval(sql, org_id) == "Acme Sports"  # blank = not provided
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)
