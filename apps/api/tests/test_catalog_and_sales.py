"""Catalog CSV (SKU, category, image_url; re-upload updates by SKU) and
sales CSV (re-uploads replace days instead of double-counting; unmatched
SKUs link once the product exists)."""

import uuid

import pytest

from app.catalog_fields import clean_image_url, clean_sku, split_category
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
