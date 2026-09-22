"""Real-account scenario test: the "nexsys brands" org (Consumer
Electronics, srotte1992@gmail.com) already has one manually-added product
(JBL Speaker, no description -> no category, no embedding, never mapped to
any trend). This script:

1. Logs in as that real user (dev-login, same account used in the browser).
2. Backfills a real description onto the existing JBL Speaker product (the
   manual "New Product" form never asked for one, so it had nothing for
   attribute extraction/embedding to work from).
3. Uploads a CSV of 9 more real consumer-electronics products, so the org
   has a proper 10+ item catalog.
4. Runs the full pipeline: ingest -> detect -> classify -> dedup (trend
   detection) -> map_products_to_trends -> score_trend_relevance ->
   score_opportunities -> compute_purchase_recommendations, then the
   forecasting-engine's product_keyword_refresh / category_popularity /
   demand_signal jobs (separate container, separate DB role).
5. Reports exactly what this org's catalog now shows: search volume per
   product, trend matches, demand signals, opportunities + AI explanations.

Not a pass/fail smoke test — a diagnostic run against the real Docker
stack, same style as seller_journey_scenario_test.py.
"""

from __future__ import annotations

import asyncio
import json
import time

import httpx

BASE_URL = "http://localhost:8000"
REAL_EMAIL = "srotte1992@gmail.com"

CATALOG_CSV = """name,description
Bose SoundLink Mini Speaker,Compact Bluetooth speaker with rich room-filling sound and long-lasting battery for home and travel use
Sony WH-1000XM5 Headphones,Wireless noise-cancelling over-ear headphones with adaptive sound control and 30-hour battery life
Apple AirPods Pro,True wireless earbuds with active noise cancellation spatial audio and sweat resistance for workouts
Anker Soundcore Motion Boom,Rugged portable Bluetooth speaker with deep bass IPX7 waterproofing and built-in party lighting
Samsung Galaxy Buds2 Pro,Compact true wireless earbuds with intelligent active noise cancellation and Hi-Fi 24-bit audio
JBL Charge 5 Portable Speaker,Waterproof portable Bluetooth speaker with powerful bass and a built-in power bank for charging devices
Marshall Emberton Bluetooth Speaker,Compact retro-styled portable speaker delivering signature Marshall sound with a rugged weatherproof build
Ultimate Ears Wonderboom 3,Small durable waterproof Bluetooth speaker with 360 degree sound designed for outdoor adventures
Beats Studio Buds Plus,Wireless noise-cancelling earbuds with a compact design and clear dynamic sound for everyday listening
"""

JBL_SPEAKER_DESCRIPTION = (
    "Portable Bluetooth speaker with deep bass, waterproof design, and a 12-hour "
    "battery for home and outdoor listening."
)


def header(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


async def run_api_task(module: str, fn: str) -> dict:
    proc = await asyncio.create_subprocess_exec(
        "docker", "compose", "-f", "infra/docker-compose.yml", "exec", "-T", "api",
        "python", "-c",
        f"from {module} import {fn}; import json; print('__RESULT__' + json.dumps({fn}(), default=str))",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    out_text = out.decode(errors="replace")
    for line in out_text.splitlines():
        if line.startswith("__RESULT__"):
            return json.loads(line[len("__RESULT__"):])
    print(f"  [warn] {module}.{fn} produced no __RESULT__ line")
    if err:
        print("  stderr tail:", err.decode(errors="replace")[-1500:])
    return {}


async def run_forecasting_task(module: str, fn: str) -> dict:
    proc = await asyncio.create_subprocess_exec(
        "docker", "compose", "-f", "infra/docker-compose.yml", "exec", "-T", "forecasting-engine",
        "python", "-c",
        f"from {module} import {fn}; import json; print('__RESULT__' + json.dumps({fn}(), default=str))",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await proc.communicate()
    out_text = out.decode(errors="replace")
    for line in out_text.splitlines():
        if line.startswith("__RESULT__"):
            return json.loads(line[len("__RESULT__"):])
    print(f"  [warn] {module}.{fn} produced no __RESULT__ line")
    if err:
        print("  stderr tail:", err.decode(errors="replace")[-1500:])
    return {}


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=60.0) as client:
        header("1. Log in as the real seller account")
        r = await client.post("/auth/dev-login", json={"email": REAL_EMAIL})
        identity_token = r.json()["identity_token"]
        r = await client.post("/auth/login", headers={"Authorization": f"Bearer {identity_token}"})
        session = r.json()
        token = session["access_token"]
        org_id = session["organization_id"]
        headers = {"Authorization": f"Bearer {token}"}
        print(f"  org_id={org_id}")

        header("2. Backfill a description on the existing JBL Speaker product")
        r = await client.get("/products", headers=headers)
        products = r.json()
        jbl = next((p for p in products if p["name"].strip().lower() == "jbl speaker"), None)
        if jbl is None:
            print("  [warn] no product literally named 'JBL Speaker' found — skipping backfill")
        else:
            r = await client.patch(
                f"/products/{jbl['id']}", json={"description": JBL_SPEAKER_DESCRIPTION}, headers=headers
            )
            print(f"  patched {jbl['id']}: status={r.status_code}")

        header("3. Upload 9 more consumer-electronics products (CSV)")
        files = {"file": ("catalog.csv", CATALOG_CSV, "text/csv")}
        r = await client.post("/products/catalog/upload", files=files, headers=headers)
        upload = r.json()
        upload_id = upload["id"]
        print(f"  upload accepted: {upload_id}, status={upload['status']}")

        for _ in range(90):
            r = await client.get(f"/products/catalog/uploads/{upload_id}", headers=headers)
            upload = r.json()
            if upload["status"] in ("completed", "failed"):
                break
            time.sleep(1.0)
        print(f"  final status: {upload['status']} — "
              f"{upload['success_count']} succeeded, {upload['error_count']} failed")
        if upload.get("errors"):
            print("  errors:", upload["errors"])

        r = await client.get("/products", headers=headers)
        products = r.json()
        print(f"  {len(products)} products now in catalog:")
        for p in products:
            print(f"    - {p['name']!r}: category={p['category']!r}, tags={p['tags']!r}")

        header("4. Run the trend-matching + scoring pipeline (apps/api)")
        api_steps = [
            ("app.tasks.detection", "run_ingestion_pipeline"),
            ("app.tasks.mapping", "map_products_to_trends_task"),
            ("app.tasks.relevance", "score_trend_relevance_task"),
            ("app.tasks.opportunity", "score_opportunities_task"),
        ]
        for module, fn in api_steps:
            print(f"  running {module}.{fn} ...")
            result = await run_api_task(module, fn)
            print(f"    -> {result}")

        header("5. Run the DataForSEO / demand-signal jobs (apps/forecasting-engine)")
        forecasting_steps = [
            ("app.jobs.product_keyword_refresh", "run_product_keyword_refresh_sync"),
            ("app.jobs.category_popularity", "run_category_popularity_rollup_sync"),
            ("app.jobs.demand_signal", "run_demand_signal_computation_sync"),
        ]
        for module, fn in forecasting_steps:
            print(f"  running {module}.{fn} ...")
            result = await run_forecasting_task(module, fn)
            print(f"    -> {result}")

        header("6. What this seller now actually sees")

        r = await client.get("/trends", headers=headers)
        trends = r.json()
        print(f"\n  Platform-wide trends ({len(trends)} total):")
        for t in trends:
            print(f"    - {t['name'][:70]!r} | category={t['category']} | relevant={t['relevant']} "
                  f"| trend_strength={t['trend_strength']}")

        for p in products:
            pid = p["id"]
            print(f"\n  --- {p['name']} ---")
            r = await client.get(f"/products/{pid}/trends", headers=headers)
            mapped = r.json()
            if mapped:
                for m in mapped:
                    print(f"    matched trend: {m['trend_name'][:70]!r} (match_score={m['match_score']}, "
                          f"opportunity={m['opportunity']}, action={m['action']})")
            else:
                print("    no trend mapping yet")

            r = await client.get(f"/products/{pid}/demand-signal", headers=headers)
            signals = r.json()
            if signals:
                for s in signals:
                    print(f"    demand signal: {s['demand_signal']} (level={s['signal_level']}, "
                          f"search_volume_contribution={s['search_volume_contribution']}, "
                          f"confidence={s['confidence']})")
            else:
                print("    no demand signal computed yet")

        header("7. Opportunities + AI-written explanations")
        r = await client.get("/opportunities", headers=headers)
        opportunities = r.json()
        if not opportunities:
            print("  none generated this run")
        for o in opportunities:
            r = await client.get(f"/opportunities/{o['id']}", headers=headers)
            detail = r.json()
            print(f"\n  {o['trend_name'][:70]!r} -> action={o['action']}, opportunity={o['opportunity']}")
            if detail.get("explanation"):
                print(f"    why_matched: {detail['explanation']['why_matched']}")
                print(f"    suggested_next_step: {detail['explanation']['suggested_next_step']}")
            else:
                print("    no explanation yet")

        header("Done")


if __name__ == "__main__":
    asyncio.run(main())
