"""End-to-end proof of Sprint 11's acceptance criteria
(docs/FORECASTING_ENGINE_PLAN.md): "Given the new service is running via
docker compose up, when a CSV of synthetic sales history is uploaded for a
demo org, then rows land in sales_history scoped to that org only, and
rls_audit.py reports no gap on the three new tenant tables."

Exercises: signup -> create two products with a sku -> CSV sales upload
(one good row per product, one unmatched-sku row, one malformed row) ->
poll the upload to completion -> verify sales_history rows via the admin
DSN, scoped to this org and no other.

The RLS-audit half of the acceptance criteria is checked separately by
running scripts/rls_audit.py itself (it's a generic, table-agnostic
audit — see its own docstring — so no forecasting-specific change to that
script was needed for it to already cover sales_uploads, sales_history,
product_demand_signals, and forecast_outcomes).

Run inside the compose stack (hits its own uvicorn on localhost:8000):

    docker compose exec api python -m scripts.forecasting_engine_smoke_test
"""

import asyncio
import io
import uuid

import asyncpg
import httpx

from app.config import settings

BASE_URL = "http://localhost:8000"
ORG_NAME = "Forecasting Engine Smoke Test Org"

SALES_CSV = (
    "date,sku,units_sold,revenue,discount,sales_channel\n"
    "2026-06-01,SKU-BOTTLE,12,336.00,0,online\n"
    "2026-06-02,SKU-BOTTLE,9,252.00,0,online\n"
    "2026-06-01,SKU-MAT,6,270.00,0,online\n"
    "2026-06-03,SKU-UNKNOWN,4,88.00,0,online\n"  # matches no product -> kept, unresolved (warning, not error)
    "2026-06-04,SKU-MAT,not-a-number,0,0,online\n"  # malformed units_sold -> row-level error
)


async def main() -> None:
    try:
        await _run()
    finally:
        # try/finally, not just "after the async with block" (the pattern
        # scripts/onboarding_catalog_smoke_test.py uses) — this test's own
        # cross-org leak check is sensitive to a previous FAILED run's data
        # never getting cleaned up (a raised AssertionError would otherwise
        # skip cleanup entirely, and the next run would then see that
        # stale org's rows and misreport them as a real RLS leak).
        await _cleanup()


async def _run() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        # --- signup ------------------------------------------------------
        email = f"forecasting-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": email})
        assert r.status_code == 200, r.text
        identity_token = r.json()["identity_token"]

        r = await client.post(
            "/auth/signup",
            json={"organization_name": ORG_NAME},
            headers={"Authorization": f"Bearer {identity_token}"},
        )
        assert r.status_code == 200, r.text
        session = r.json()
        org_id = session["organization_id"]
        auth_headers = {"Authorization": f"Bearer {session['access_token']}"}
        print("PASS: signup created an organization")

        # --- two products with a sku, so the CSV's SKU match can succeed ----
        r = await client.post(
            "/products",
            json={"name": "Insulated Water Bottle", "description": "Demo product", "sku": "SKU-BOTTLE"},
            headers=auth_headers,
        )
        assert r.status_code == 201, r.text
        bottle_product_id = r.json()["id"]

        r = await client.post(
            "/products",
            json={"name": "Yoga Mat", "description": "Demo product", "sku": "SKU-MAT"},
            headers=auth_headers,
        )
        assert r.status_code == 201, r.text
        print("PASS: two demo products created, each with a sku")

        # --- CSV sales upload, including an unmatched sku and a bad row -----
        files = {"file": ("sales.csv", io.BytesIO(SALES_CSV.encode("utf-8")), "text/csv")}
        r = await client.post("/sales/upload", files=files, headers=auth_headers)
        assert r.status_code == 202, r.text
        upload = r.json()
        assert upload["status"] == "pending"
        print("PASS: sales CSV upload accepted, dispatched to the Celery worker")

        upload_id = upload["id"]
        for _ in range(20):
            await asyncio.sleep(0.5)
            r = await client.get(f"/sales/uploads/{upload_id}", headers=auth_headers)
            assert r.status_code == 200, r.text
            upload = r.json()
            if upload["status"] in ("completed", "failed"):
                break
        else:
            raise AssertionError(f"FAIL: sales upload did not finish processing in time: {upload}")

        assert upload["status"] == "completed", f"FAIL: upload failed: {upload}"
        assert upload["total_rows"] == 5, f"FAIL: expected 5 rows, got {upload}"
        assert upload["success_count"] == 4, f"FAIL: expected 4 successful rows, got {upload}"
        assert upload["error_count"] == 1, f"FAIL: expected 1 row-level error (bad units_sold), got {upload}"
        error_messages = [e["message"] for e in upload["errors"] if e["severity"] == "error"]
        assert any("not a non-negative integer" in m for m in error_messages), (
            f"FAIL: expected a malformed-units_sold row error, got {error_messages}"
        )
        warning_messages = [e["message"] for e in upload["errors"] if e["severity"] == "warning"]
        assert any("matches no product" in m for m in warning_messages), (
            f"FAIL: expected an unmatched-sku warning, got {warning_messages}"
        )
        print(
            f"PASS: sales CSV worker processes row-by-row — 4 succeeded (1 with an unresolved sku), "
            f"1 rejected with '{error_messages[0]}'"
        )

        # --- verify rows landed, scoped to this org, resolved by sku -------
        admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
        conn = await asyncpg.connect(admin_dsn)
        try:
            rows = await conn.fetch(
                "SELECT sku, product_id, units_sold FROM sales_history WHERE organization_id = $1 ORDER BY sale_date",
                uuid.UUID(org_id),
            )
            assert len(rows) == 4, f"FAIL: expected 4 sales_history rows for this org, got {len(rows)}"
            by_sku = {row["sku"]: row for row in rows if row["sku"] != "SKU-UNKNOWN"}
            assert str(by_sku["SKU-BOTTLE"]["product_id"]) == bottle_product_id, "FAIL: SKU-BOTTLE row not resolved to its product"
            unresolved = [row for row in rows if row["sku"] == "SKU-UNKNOWN"]
            assert len(unresolved) == 1 and unresolved[0]["product_id"] is None, (
                "FAIL: SKU-UNKNOWN row should be kept with product_id=NULL, not dropped or mis-resolved"
            )
            print("PASS: sales_history rows resolved by sku where possible, kept unresolved otherwise")

            # A different org must never see these rows — RLS, not just an
            # application-level filter (BR-009).
            other_org_rows = await conn.fetch(
                "SELECT count(*) AS n FROM sales_history WHERE organization_id != $1 AND sku LIKE 'SKU-%'",
                uuid.UUID(org_id),
            )
            assert other_org_rows[0]["n"] == 0, "FAIL: found this test's SKUs under a different organization_id"
            print("PASS: sales_history rows are scoped to this org only")
        finally:
            await conn.close()

        print("\nAll forecasting-engine (Sprint 11) smoke tests passed.")


async def _cleanup() -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute(
            "DELETE FROM sales_history WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        await conn.execute(
            "DELETE FROM sales_uploads WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        # Product creation triggers an async client-graph rebuild (§16) —
        # by the time this cleanup runs (after polling the sales upload to
        # completion), that task has usually already landed a row here, so
        # it must be deleted before organizations or the FK violates.
        await conn.execute(
            "DELETE FROM client_graph_versions WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        await conn.execute(
            "DELETE FROM products WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME
        )
        await conn.execute(
            "DELETE FROM users WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME
        )
        await conn.execute(
            "DELETE FROM business_profiles WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        await conn.execute("DELETE FROM organizations WHERE name = $1", ORG_NAME)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
