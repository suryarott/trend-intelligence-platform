"""End-to-end seller-journey scenario test: sign up -> upload a catalog ->
run the real pipeline (product/trend mapping, relevance, opportunities,
demand signals, purchase recommendations) -> report what each product
actually shows a seller, against the live Docker stack.

Not a pass/fail smoke test like the other scripts in this directory --
this one is a diagnostic run, meant to show exactly which parts of the
"upload catalog -> see trend info for my products" journey produce real,
useful output today vs. degrade for a documented reason (most commonly:
ANTHROPIC_API_KEY not configured, so LLM-driven classification/attribute-
extraction/explanation steps fall back to their own graceful defaults
rather than failing the pipeline).

Triggers background jobs directly (asyncio.run against each task's own
sync entrypoint) rather than through Celery, so this runs to completion
in one process without waiting on the beat schedule.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import sys
import time

import httpx

BASE_URL = "http://localhost:8000"
DEMO_EMAIL = "journey-test-3@aurorafootwear.example"
ORG_NAME = "Aurora Footwear Co"

CATALOG_CSV = """name,description
Cushioned Recovery Slides,Orthotic-style cushioned slides for post-workout recovery wear
Trail Running Shoes,Breathable trail running shoes built for daily long-distance runs
Ceramic Desk Speaker,Minimalist ceramic-bodied desk audio speaker for home offices
Merino Wool Crew Socks,Moisture-wicking merino wool crew socks for everyday wear
"""


def header(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


async def run_task(module: str, fn: str) -> dict:
    """Runs one backend task in-process inside the api container, same
    approach used for the forecasting-engine jobs earlier this session."""
    proc = await asyncio.create_subprocess_exec(
        "python",
        "-c",
        f"from {module} import {fn}; import json; print('__RESULT__' + json.dumps({fn}(), default=str))",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd="/app",
    )
    out, err = await proc.communicate()
    out_text = out.decode(errors="replace")
    for line in out_text.splitlines():
        if line.startswith("__RESULT__"):
            return json.loads(line[len("__RESULT__"):])
    print(f"  [warn] {module}.{fn} produced no __RESULT__ line")
    if err:
        print("  stderr tail:", err.decode(errors="replace")[-800:])
    return {}


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        header("1. Sign up a fresh seller org")
        r = await client.post("/auth/dev-login", json={"email": DEMO_EMAIL})
        identity_token = r.json()["identity_token"]
        r = await client.post(
            "/auth/signup", json={"organization_name": ORG_NAME},
            headers={"Authorization": f"Bearer {identity_token}"},
        )
        if r.status_code == 409:
            r = await client.post("/auth/login", headers={"Authorization": f"Bearer {identity_token}"})
        session = r.json()
        token = session["access_token"]
        org_id = session["organization_id"]
        headers = {"Authorization": f"Bearer {token}"}
        print(f"  org_id={org_id}")

        await client.patch("/organizations/me", json={
            "industry": "Footwear", "primary_market": "North America (US & CA)", "price_position": "PREMIUM",
        }, headers=headers)
        print("  business profile set: Footwear / North America / Premium")

        header("2. Upload a product catalog (CSV)")
        files = {"file": ("catalog.csv", CATALOG_CSV, "text/csv")}
        r = await client.post("/products/catalog/upload", files=files, headers=headers)
        upload = r.json()
        upload_id = upload["id"]
        print(f"  upload accepted: {upload_id}, status={upload['status']}")

        for _ in range(60):
            r = await client.get(f"/products/catalog/uploads/{upload_id}", headers=headers)
            upload = r.json()
            if upload["status"] in ("completed", "failed"):
                break
            time.sleep(1.0)
        # A real LLM provider (Groq/Anthropic) makes per-row attribute
        # extraction meaningfully slower than the disabled/no-key case
        # this script was first written against — 60x1s beats the
        # original 20x0.5s poll window that caught this upload mid-flight.
        print(f"  final status: {upload['status']} — "
              f"{upload['success_count']} succeeded, {upload['error_count']} failed")
        if upload.get("errors"):
            print("  errors:", upload["errors"])

        r = await client.get("/products", headers=headers)
        products = r.json()
        print(f"  {len(products)} products now in catalog:")
        for p in products:
            print(f"    - {p['name']!r}: category={p['category']!r}, tags={p['tags']!r}")

        header("3. Run the trend-matching + scoring pipeline for real")
        steps = [
            ("app.tasks.detection", "classify_trends_task"),
            ("app.tasks.mapping", "map_products_to_trends_task"),
            ("app.tasks.relevance", "score_trend_relevance_task"),
            ("app.tasks.opportunity", "score_opportunities_task"),
            ("app.tasks.purchase_recommendation", "compute_purchase_recommendations_task"),
        ]
        for module, fn in steps:
            print(f"  running {module}.{fn} ...")
            result = await run_task(module, fn)
            print(f"    -> {result}")

        header("4. What the seller would actually see")

        r = await client.get("/trends", headers=headers)
        trends = r.json()
        print(f"\n  Platform-wide trends ({len(trends)} total):")
        for t in trends:
            print(f"    - {t['name'][:60]!r} | category={t['category']} | relevant={t['relevant']} "
                  f"| trend_strength={t['trend_strength']}")

        for p in products:
            pid = p["id"]
            print(f"\n  --- {p['name']} ---")
            r = await client.get(f"/products/{pid}/trends", headers=headers)
            mapped = r.json()
            if mapped:
                for m in mapped:
                    print(f"    matched trend: {m['trend_name'][:60]!r} (match_score={m['match_score']}, "
                          f"opportunity={m['opportunity']}, action={m['action']})")
            else:
                print("    no trend mapping yet")

            r = await client.get(f"/products/{pid}/demand-signal", headers=headers)
            signals = r.json()
            if signals:
                for s in signals:
                    print(f"    demand signal: {s['demand_signal']} (level={s['signal_level']}, "
                          f"confidence={s['confidence']})")
            else:
                print("    no demand signal computed yet")

            r = await client.get(f"/products/{pid}/purchase-recommendation", headers=headers)
            recs = r.json()
            if recs:
                for rec in recs:
                    print(f"    purchase recommendation: buy {rec['recommended_qty']} "
                          f"(risk={rec['risk_level']})")
            else:
                print("    no purchase recommendation yet")

        header("5. Opportunities + AI-written (or fallback) explanations")
        r = await client.get("/opportunities", headers=headers)
        opportunities = r.json()
        if not opportunities:
            print("  none generated this run")
        for o in opportunities:
            r = await client.get(f"/opportunities/{o['id']}", headers=headers)
            detail = r.json()
            print(f"\n  {o['trend_name'][:60]!r} -> action={o['action']}, opportunity={o['opportunity']}")
            if detail.get("explanation"):
                print(f"    why_matched: {detail['explanation']['why_matched']}")
                print(f"    suggested_next_step: {detail['explanation']['suggested_next_step']}")
            else:
                print("    no explanation yet")

        header("Done")


if __name__ == "__main__":
    asyncio.run(main())
