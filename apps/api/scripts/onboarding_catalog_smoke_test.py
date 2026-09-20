"""End-to-end proof of Sprint 1-2's exit criteria: "Completing signup + org
+ profile + catalog produces an organization with >=1 product and a
business_profile."

Exercises: signup -> org setup (PATCH /organizations/me) -> business
profile (PUT /business-profiles/{org_id}) -> manual product create ->
CSV catalog upload with a deliberately bad row -> poll the upload to
completion -> list products.

Attribute extraction (category/tags) runs for real against Anthropic if
ANTHROPIC_API_KEY is set; if it isn't, AnthropicLLMClient fails loudly at
construction (by design — see app/llm.py) and both call sites catch that
and still create the product/row without category/tags. This test passes
either way and reports which mode it ran in, since catalog creation must
never depend on the LLM call succeeding.

Run inside the compose stack (hits its own uvicorn on localhost:8000):

    docker compose exec api python -m scripts.onboarding_catalog_smoke_test
"""

import asyncio
import io
import uuid

import asyncpg
import httpx

from app.config import settings

BASE_URL = "http://localhost:8000"
ORG_NAME = "Onboarding Catalog Smoke Test Org"

GOOD_CSV = (
    "name,description\n"
    "Insulated Water Bottle,Stainless steel bottle that keeps drinks cold for 24 hours\n"
    "Trail Running Cap,Lightweight breathable cap for trail running\n"
    "No Description Row,\n"  # deliberately missing description -> row-level error
)


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        # --- signup ------------------------------------------------------
        email = f"onboarding-{uuid.uuid4()}@example.com"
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
        print("PASS: signup created an organization + business_profile (Sprint 0 behavior)")

        # --- org setup -----------------------------------------------------
        r = await client.patch(
            "/organizations/me",
            json={"industry": "outdoor_gear", "primary_market": "US", "price_position": "mid"},
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        org = r.json()
        assert org["industry"] == "outdoor_gear"
        print("PASS: PATCH /organizations/me updates onboarding fields")

        # --- business profile -----------------------------------------------
        r = await client.put(
            f"/business-profiles/{org_id}",
            json={
                "audience_description": "Active-lifestyle consumers, 25-40, US",
                "geography": ["US"],
                "brand_constraints": ["no synthetic leather"],
                "competitors": ["Yeti", "Hydro Flask"],
            },
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        profile = r.json()
        assert profile["organization_id"] == org_id
        assert profile["competitors"] == ["Yeti", "Hydro Flask"]
        print("PASS: PUT /business-profiles/{org_id} fills in the profile")

        # A different org must not be able to touch this one's profile.
        r = await client.get(f"/business-profiles/{uuid.uuid4()}", headers=auth_headers)
        assert r.status_code == 403, r.text
        print("PASS: business profile access is rejected for a mismatched org_id (403)")

        # --- manual product create -------------------------------------------
        r = await client.post(
            "/products",
            json={"name": "Insulated Water Bottle", "description": "Stainless steel, 24oz, keeps drinks cold"},
            headers=auth_headers,
        )
        assert r.status_code == 201, r.text
        manual_product = r.json()
        extraction_ran_for_real = manual_product["category"] is not None
        print(
            f"PASS: manual product create succeeds "
            f"(attribute extraction {'ran for real' if extraction_ran_for_real else 'was unavailable — no ANTHROPIC_API_KEY, product still created'})"
        )

        # --- CSV catalog upload, including a bad row --------------------------
        files = {"file": ("catalog.csv", io.BytesIO(GOOD_CSV.encode("utf-8")), "text/csv")}
        r = await client.post("/products/catalog/upload", files=files, headers=auth_headers)
        assert r.status_code == 202, r.text
        upload = r.json()
        assert upload["status"] == "pending"
        print("PASS: CSV catalog upload accepted, dispatched to the Celery worker")

        upload_id = upload["id"]
        for attempt in range(20):
            await asyncio.sleep(0.5)
            r = await client.get(f"/products/catalog/uploads/{upload_id}", headers=auth_headers)
            assert r.status_code == 200, r.text
            upload = r.json()
            if upload["status"] in ("completed", "failed"):
                break
        else:
            raise AssertionError(f"FAIL: catalog upload did not finish processing in time: {upload}")

        assert upload["status"] == "completed", f"FAIL: upload failed: {upload}"
        assert upload["total_rows"] == 3, f"FAIL: expected 3 rows, got {upload}"
        assert upload["success_count"] == 2, f"FAIL: expected 2 successful rows, got {upload}"
        assert upload["error_count"] == 1, f"FAIL: expected 1 row-level error, got {upload}"
        error_messages = [e["message"] for e in upload["errors"] if e["severity"] == "error"]
        assert any("missing description" in m for m in error_messages), (
            f"FAIL: expected a 'missing description' row error, got {error_messages}"
        )
        print(
            f"PASS: CSV worker processes row-by-row — 2 succeeded, 1 rejected with "
            f"'{error_messages[0]}'"
        )

        # --- final state: >=1 product + business_profile (Sprint 1-2 exit criteria) --
        r = await client.get("/products", headers=auth_headers)
        assert r.status_code == 200, r.text
        products = r.json()
        assert len(products) >= 3, f"FAIL: expected >=3 products (1 manual + 2 CSV), got {len(products)}"
        sources = {p["source"] for p in products}
        assert sources == {"manual", "csv_upload"}, f"FAIL: unexpected product sources: {sources}"
        print(f"PASS: organization has {len(products)} products and a business_profile — Sprint 1-2 exit criteria met")

        print("\nAll onboarding/catalog smoke tests passed.")

    # --- cleanup -----------------------------------------------------------
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        await conn.execute(
            "DELETE FROM products WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        await conn.execute(
            "DELETE FROM catalog_uploads WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        await conn.execute(
            "DELETE FROM users WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)", ORG_NAME
        )
        await conn.execute(
            "DELETE FROM business_profiles WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        # Same FK-ordering gap Sprint 11's own smoke test already hit and
        # fixed (client_graph_versions references organizations) — this
        # script never got the same fix since it predates that one.
        await conn.execute(
            "DELETE FROM client_graph_versions WHERE organization_id IN (SELECT id FROM organizations WHERE name = $1)",
            ORG_NAME,
        )
        await conn.execute("DELETE FROM organizations WHERE name = $1", ORG_NAME)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
