"""Proof of Sprint 13's Shopify half without a live Shopify account (none
exists for this codebase yet — see app/connectors/shopify.py's own
[NEEDS VALIDATION]). Splits verification exactly where the real
credentials gate sits:

  - _order_to_sales_rows / _next_page (app/connectors/shopify.py) — pure
    transforms, tested here against synthetic but realistically-shaped
    Shopify Admin API JSON.
  - sync_shopify_orders_task's disabled-connector path — proves the
    periodic beat task no-ops cleanly (same "skipped_disabled" contract
    as every other off-by-default connector) rather than erroring every
    6 hours on a deployment with no Shopify store configured, which is
    every deployment right now.
  - _insert_sales_rows (app/tasks/shopify_sync.py) — the DB half, called
    directly with synthetic rows (bypassing the real fetch_orders() HTTP
    call entirely) to prove SKU resolution and migration 0027's dedup
    key both work end-to-end against a real Postgres.

Run inside the compose stack:

    docker compose exec api python -m scripts.shopify_sync_smoke_test
"""

import asyncio
import uuid
from datetime import date

import asyncpg

from app.config import settings
from app.connectors.shopify import _next_page, _order_to_sales_rows
from app.db import fresh_worker_session, set_tenant
from app.tasks.shopify_sync import _insert_sales_rows, _sync

ORG_NAME = "Shopify Sync Smoke Test Org"

SAMPLE_ORDER = {
    "id": 1001,
    "created_at": "2026-06-15T10:00:00-04:00",
    "line_items": [
        {"id": 5001, "sku": "SS-BOTTLE", "quantity": 3, "price": "28.00", "total_discount": "0.00"},
        {"id": 5002, "sku": "SS-UNKNOWN", "quantity": 1, "price": "15.00", "total_discount": "2.00"},
        {"id": 5003, "sku": "", "quantity": 1, "price": "10.00", "total_discount": "0.00"},  # no SKU -> skipped
    ],
}


def test_pure_transforms() -> None:
    rows = _order_to_sales_rows(SAMPLE_ORDER)
    assert len(rows) == 2, f"FAIL: expected 2 rows (the no-SKU line item skipped), got {rows}"

    bottle = next(r for r in rows if r["sku"] == "SS-BOTTLE")
    assert bottle["units_sold"] == 3, f"FAIL: {bottle}"
    assert bottle["revenue"] == 84.00, f"FAIL: expected 28.00*3 - 0 discount = 84.00, got {bottle}"
    assert bottle["date"] == date(2026, 6, 15), f"FAIL: expected a real date object (UTC-normalized), got {bottle}"
    assert bottle["external_id"] == "shopify-line-1001-5001", f"FAIL: {bottle}"

    unknown = next(r for r in rows if r["sku"] == "SS-UNKNOWN")
    assert unknown["revenue"] == 13.00, f"FAIL: expected 15.00*1 - 2.00 discount = 13.00, got {unknown}"
    print(f"PASS: _order_to_sales_rows flattens line items correctly, skips the no-SKU one: {rows}")

    link_header = (
        '<https://shop.myshopify.com/admin/api/2024-01/orders.json?page_info=abc123>; rel="next", '
        '<https://shop.myshopify.com/admin/api/2024-01/orders.json?page_info=xyz789>; rel="previous"'
    )
    next_url, params = _next_page(link_header)
    assert next_url == "https://shop.myshopify.com/admin/api/2024-01/orders.json?page_info=abc123", f"FAIL: {next_url}"
    assert params == {}, f"FAIL: expected empty params alongside a page_info URL, got {params}"
    print(f"PASS: _next_page extracts rel=\"next\" from a real Link header shape: {next_url}")

    assert _next_page(None) == (None, {})
    assert _next_page('<url>; rel="previous"') == (None, {})
    print("PASS: _next_page returns no next page when the Link header has none")


async def test_disabled_connector_noop() -> None:
    assert not settings.shopify_connector_enabled, (
        "FAIL: this test assumes shopify_connector_enabled=False (no real credentials exist for this codebase yet); "
        "if you've turned it on for real, this smoke test's disabled-path assertion no longer applies."
    )
    result = await _sync()
    assert result.get("skipped_disabled") is True, f"FAIL: expected a clean no-op with the connector disabled, got {result}"
    print(f"PASS: sync_shopify_orders_task no-ops cleanly when disabled: {result}")


async def test_insert_sales_rows_dedup_and_sku_match() -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        org_id = await conn.fetchval("INSERT INTO organizations (name) VALUES ($1) RETURNING id", ORG_NAME)
        product_id = await conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source) VALUES ($1, 'Demo Bottle', 'SS-BOTTLE', 'manual') RETURNING id",
            org_id,
        )
    finally:
        await conn.close()

    try:
        rows = [
            {"external_id": "shopify-line-1001-5001", "date": date(2026, 6, 15), "sku": "SS-BOTTLE", "units_sold": 3, "revenue": 84.0, "discount": 0.0, "sales_channel": "shopify"},
            {"external_id": "shopify-line-1001-5002", "date": date(2026, 6, 15), "sku": "SS-UNKNOWN", "units_sold": 1, "revenue": 13.0, "discount": 2.0, "sales_channel": "shopify"},
        ]

        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            inserted, unmatched = await _insert_sales_rows(db, org_id, rows)
        assert inserted == 2, f"FAIL: expected 2 rows inserted, got {inserted}"
        assert unmatched == 1, f"FAIL: expected 1 unmatched sku (SS-UNKNOWN), got {unmatched}"
        print(f"PASS: first insert — {inserted} rows, {unmatched} unmatched SKU")

        # Re-run with the SAME external_ids (simulating a re-sync of an
        # overlapping cursor window) — migration 0027's dedup key must make
        # this a no-op, not duplicate rows.
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            inserted_again, _ = await _insert_sales_rows(db, org_id, rows)
        assert inserted_again == 0, f"FAIL: expected 0 new rows on a re-sync of the same external_ids, got {inserted_again}"
        print("PASS: re-inserting the same external_ids is a no-op — migration 0027's dedup key works")

        conn = await asyncpg.connect(admin_dsn)
        try:
            row = await conn.fetchrow(
                "SELECT product_id FROM sales_history WHERE organization_id = $1 AND sku = 'SS-BOTTLE'", org_id
            )
            assert row is not None and str(row["product_id"]) == str(product_id), f"FAIL: SS-BOTTLE row not resolved to its product: {row}"
            print("PASS: SS-BOTTLE row correctly resolved to the matching product by sku")
        finally:
            await conn.close()
    finally:
        # try/finally, not just "at the end" — same Sprint 11 lesson
        # (scripts/forecasting_engine_smoke_test.py's own docstring): an
        # assertion failure above must not skip cleanup and leave this org
        # for the next run to trip over.
        conn = await asyncpg.connect(admin_dsn)
        try:
            await conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
            await conn.execute("DELETE FROM products WHERE organization_id = $1", org_id)
            await conn.execute("DELETE FROM organizations WHERE id = $1", org_id)
        finally:
            await conn.close()


async def main() -> None:
    test_pure_transforms()
    await test_disabled_connector_noop()
    await test_insert_sales_rows_dedup_and_sku_match()
    print("\nAll Shopify sync (Sprint 13) smoke tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
