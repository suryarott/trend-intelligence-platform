"""End-to-end proof of Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md):
extending Admin Rules/Scoring Management to forecast_rules, the new
data-sufficiency-by-org panel, and Admin Monitoring showing
apps/forecasting-engine's job runs — against the real HTTP API with a
real platform_admin session, same bootstrap pattern as
scripts/admin_smoke_test.py.

Covers Sprint 14's own acceptance criterion directly: publishing a new
forecast_rules version only flips `active`; a pre-existing
product_demand_signals row's forecast_rules_version stays exactly what it
was computed under (no retroactive mutation) — the identical BR-018 check
admin_smoke_test.py already runs for scoring_rules, applied here to the
new table.

Restores forecast_rules to v1-active before exiting, regardless of
pass/fail — Sprint 12/13's own smoke tests assert exact numeric values
computed under v1's weights; leaving a draft version active here would
silently break them on their next run.

Run inside the compose stack:

    docker compose exec api python -m scripts.admin_forecasting_smoke_test
"""

import asyncio
import uuid
from datetime import date, timedelta

import asyncpg
import httpx
from celery import Celery

from app.config import settings

BASE_URL = "http://localhost:8000"
ORG_NAME = "Admin Forecasting Smoke Test Org"
INSUFFICIENT_ORG_NAME = "Admin Forecasting Smoke Test Org (Insufficient)"
DRAFT_VERSION = f"smoke-test-{uuid.uuid4().hex[:8]}"

_FORECASTING_BROKER = "redis://redis:6379/2"
_dispatch_app = Celery("admin_forecasting_smoke_test", broker=_FORECASTING_BROKER, backend=_FORECASTING_BROKER)


async def main() -> None:
    state: dict = {}
    try:
        await _run(state)
    finally:
        await _restore_v1_active()
        await _cleanup(state)


async def _run(state: dict) -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        # --- admin identity (same bootstrap as scripts/admin_smoke_test.py) ---
        admin_email = f"admin-forecasting-{uuid.uuid4()}@example.com"
        r = await client.post("/auth/dev-login", json={"email": admin_email})
        identity_token = r.json()["identity_token"]
        r = await client.post(
            "/auth/dev-admin-signup", json={"role": "platform_admin"}, headers={"Authorization": f"Bearer {identity_token}"}
        )
        assert r.status_code == 200, f"FAIL: dev-admin-signup -> {r.status_code} {r.text}"
        admin_headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        print("PASS: platform_admin identity bootstrapped")

        # --- seed a demo org/product/signal computed under v1 -----------------
        conn = await asyncpg.connect(admin_dsn)
        try:
            org_id = await conn.fetchval("INSERT INTO organizations (name) VALUES ($1) RETURNING id", ORG_NAME)
            state["org_id"] = org_id
            product_id = await conn.fetchval(
                "INSERT INTO products (organization_id, name, sku, source) VALUES ($1, 'Demo Bottle', 'AF-BOTTLE', 'manual') RETURNING id",
                org_id,
            )
            signal_id = await conn.fetchval(
                "INSERT INTO product_demand_signals "
                "(product_id, organization_id, demand_signal, signal_level, opportunity_contribution, "
                "search_volume_contribution, category_contribution, lifecycle_contribution, forecast_rules_version) "
                "VALUES ($1, $2, 67.5, 'product', 100, 50, 50, 50, 'v1') RETURNING id",
                product_id, org_id,
            )
            state["signal_id"] = signal_id
        finally:
            await conn.close()
        print("PASS: seeded a product-level DemandSignal (67.5, computed under v1's weights)")

        # --- create a draft version with different weights ---------------------
        v2_params = {
            "demand_signal": {
                "opportunity_weight": 0.25,
                "search_volume_growth_weight": 0.25,
                "category_popularity_weight": 0.25,
                "lifecycle_weight": 0.25,
                "lifecycle_multiplier": {"EMERGING": 1.0, "ACCELERATING": 1.15, "PEAK": 0.9, "DECLINING": 0.6, "DORMANT": 0.4},
            },
            "confidence_gate": 40,
            "purchase_recommendation_external_adjustment": {"weight": 0.20, "min_multiplier": 0.85, "max_multiplier": 1.25},
        }
        r = await client.post("/admin/forecast-rules", json={"version": DRAFT_VERSION, "params_json": v2_params}, headers=admin_headers)
        assert r.status_code == 201, f"FAIL: create draft -> {r.status_code} {r.text}"
        assert r.json()["active"] is False, f"FAIL: a freshly created draft must not be active: {r.json()}"
        print(f"PASS: POST /admin/forecast-rules created draft '{DRAFT_VERSION}', inactive")

        # --- simulate: recombines the SAME stored contributions under new weights ---
        r = await client.post(f"/admin/forecast-rules/{DRAFT_VERSION}/simulate", headers=admin_headers)
        assert r.status_code == 200, f"FAIL: simulate -> {r.status_code} {r.text}"
        sim_rows = r.json()
        our_row = next((row for row in sim_rows if row["product_id"] == str(product_id)), None)
        assert our_row is not None, f"FAIL: seeded signal not in simulate sample — {sim_rows}"
        assert our_row["current_demand_signal"] == 67.5, f"FAIL: {our_row}"
        # 0.25*(100+50+50+50) = 62.5 — equal weights, hand-computed.
        assert our_row["simulated_demand_signal"] == 62.5, f"FAIL: expected 62.5 under equal weights, got {our_row}"
        print(f"PASS: simulate recombines stored contributions correctly: {our_row['current_demand_signal']} -> {our_row['simulated_demand_signal']}")

        # --- publish: only flips `active`, never mutates existing signals ------
        r = await client.post(f"/admin/forecast-rules/{DRAFT_VERSION}/publish", headers=admin_headers)
        assert r.status_code == 200 and r.json()["active"] is True, f"FAIL: publish -> {r.status_code} {r.text}"
        print(f"PASS: POST /admin/forecast-rules/{DRAFT_VERSION}/publish activated it")

        conn = await asyncpg.connect(admin_dsn)
        try:
            still_v1 = await conn.fetchval("SELECT forecast_rules_version FROM product_demand_signals WHERE id = $1", signal_id)
        finally:
            await conn.close()
        assert still_v1 == "v1", (
            f"FAIL Sprint 14 acceptance criterion: publishing '{DRAFT_VERSION}' retroactively mutated an existing "
            f"product_demand_signals row's version reference — got {still_v1!r}"
        )
        print(f"PASS: Sprint 14 acceptance criterion — pre-existing signal still reads forecast_rules_version='v1' (no retroactive mutation)")

        # --- rollback back to v1 ------------------------------------------------
        r = await client.post("/admin/forecast-rules/rollback", json={"version": "v1"}, headers=admin_headers)
        assert r.status_code == 200 and r.json()["active"] is True, f"FAIL: rollback -> {r.status_code} {r.text}"
        print("PASS: POST /admin/forecast-rules/rollback restored v1 as active")

        # --- audit trail ---------------------------------------------------------
        r = await client.get("/admin/audit-logs", headers=admin_headers)
        assert r.status_code == 200, r.text
        actions = {row["action"] for row in r.json()}
        for expected in ("forecast_rules.create_draft", "forecast_rules.publish", "forecast_rules.rollback"):
            assert expected in actions, f"FAIL: '{expected}' missing from /admin/audit-logs — {actions}"
        print("PASS: every forecast_rules mutation above left an /admin/audit-logs row")

        # --- data-sufficiency-by-org panel --------------------------------------
        conn = await asyncpg.connect(admin_dsn)
        try:
            insufficient_org_id = await conn.fetchval(
                "INSERT INTO organizations (name) VALUES ($1) RETURNING id", INSUFFICIENT_ORG_NAME
            )
            state["insufficient_org_id"] = insufficient_org_id
            start = date.today() - timedelta(weeks=10)
            for offset in range(70):
                await conn.execute(
                    "INSERT INTO sales_history (organization_id, sku, sale_date, units_sold, source) VALUES ($1, 'AF-BOTTLE', $2, 5, 'csv_upload')",
                    org_id, start + timedelta(days=offset),
                )
            for offset in range(5):
                await conn.execute(
                    "INSERT INTO sales_history (organization_id, sku, sale_date, units_sold, source) VALUES ($1, 'AF-OTHER', $2, 2, 'csv_upload')",
                    insufficient_org_id, date.today() - timedelta(days=offset),
                )
        finally:
            await conn.close()

        r = await client.get("/admin/data-sufficiency", headers=admin_headers)
        assert r.status_code == 200, r.text
        by_org = {row["organization_id"]: row for row in r.json()}
        assert by_org[str(org_id)]["sufficient"] is True, f"FAIL: expected sufficient org flagged True — {by_org.get(str(org_id))}"
        assert by_org[str(insufficient_org_id)]["sufficient"] is False, f"FAIL: expected insufficient org flagged False — {by_org.get(str(insufficient_org_id))}"
        print("PASS: GET /admin/data-sufficiency correctly gates sufficient vs. insufficient orgs")

        # --- Admin Monitoring shows apps/forecasting-engine's job runs ----------
        for task_name in ("app.tasks.run_category_popularity", "app.tasks.run_demand_signal", "app.tasks.run_forecast_outcomes"):
            _dispatch_app.send_task(task_name).get(timeout=30)
        print("PASS: triggered all three apps/forecasting-engine jobs directly")

        r = await client.get("/admin/jobs", headers=admin_headers)
        assert r.status_code == 200, r.text
        job_names = {row["job_name"] for row in r.json()}
        for expected in ("category_popularity_rollup", "demand_signal_computation", "forecast_outcomes_tracking"):
            assert expected in job_names, f"FAIL: '{expected}' missing from /admin/jobs — {job_names}"
        print(f"PASS: GET /admin/jobs shows apps/forecasting-engine's job runs alongside apps/api's own: {job_names}")

        # --- retry a forecasting-engine job via the admin API itself ------------
        r = await client.post("/admin/jobs/demand_signal_computation/retry", headers=admin_headers)
        assert r.status_code == 202, f"FAIL: retry -> {r.status_code} {r.text}"
        print("PASS: POST /admin/jobs/demand_signal_computation/retry dispatched cross-service via send_task()")

        r = await client.get("/admin/audit-logs", headers=admin_headers)
        actions = {row["action"] for row in r.json()}
        assert "job.retry" in actions, f"FAIL: 'job.retry' missing from /admin/audit-logs — {actions}"
        print("PASS: the cross-service retry above also left an /admin/audit-logs row")

        print("\nAll Sprint 14 admin/monitoring smoke tests passed.")


async def _restore_v1_active() -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute("UPDATE forecast_rules SET active = false WHERE version != 'v1'")
        await conn.execute("UPDATE forecast_rules SET active = true WHERE version = 'v1'")
        await conn.execute("DELETE FROM forecast_rules WHERE version = $1", DRAFT_VERSION)
    finally:
        await conn.close()


async def _cleanup(state: dict) -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        org_id = state.get("org_id")
        insufficient_org_id = state.get("insufficient_org_id")
        for oid in (org_id, insufficient_org_id):
            if oid is None:
                continue
            await conn.execute("DELETE FROM forecast_outcomes WHERE organization_id = $1", oid)
            await conn.execute("DELETE FROM demand_signal_snapshots WHERE organization_id = $1", oid)
            await conn.execute("DELETE FROM product_demand_signals WHERE organization_id = $1", oid)
            await conn.execute("DELETE FROM sales_history WHERE organization_id = $1", oid)
            await conn.execute("DELETE FROM products WHERE organization_id = $1", oid)
            await conn.execute("DELETE FROM organizations WHERE id = $1", oid)
        # The admin identity's `users` row is left in place — same
        # reasoning as scripts/admin_smoke_test.py's own cleanup.
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
