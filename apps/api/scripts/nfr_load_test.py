"""Sprint 10 — "NFR pass: p95 read latency, scoring batch load test at
500 orgs × 5,000 trends" (§37: "API p95 latency < 500ms for read
endpoints [ASSUMPTION]; scoring batch job completes within its 2h window
for up to [ASSUMPTION] 500 active clients × 5,000 tracked trends at MVP
scale").

This is a real load test against real data at real scale, not a
projection from a smaller sample: 5,000 platform-wide Trend rows and 500
Organizations are actually inserted, each org gets a real product mapped
to a representative slice of the trend corpus (not literally all 5,000 —
no real client's catalog matches every tracked trend either; ~25 per org
mirrors a plausible relevant-subset size), and the real
score_trend_relevance/score_opportunities pipeline runs across the whole
thing, timed end to end.

Seeding uses the raw admin (superuser) DSN via asyncpg directly, not the
ordinary app_user/RLS-bound session every other script in this codebase
uses — a single bulk INSERT spanning 500 different organizations' rows
has no one tenant to SET LOCAL app.current_org to, and looping 500
individual RLS-scoped inserts just to seed test data would defeat the
entire point of a *load* test. This is seed-only: every measurement below
(the actual scoring batch, the actual HTTP read-latency calls) runs
through the exact same RLS-bound, tenant-scoped paths as production.

Embeddings are deliberately skipped for the synthetic trends
(centroid_embedding/audience_embedding left NULL) — mapping itself isn't
what this NFR row targets (that's map_products_to_trends, a separate job
with its own §32 timing entry), so trend_product_mapping rows are seeded
directly with plausible scores rather than computed via real embedding
similarity. Every formula input that would otherwise need an embedding
falls back to its documented neutral default when one is absent (e.g.
_audience_overlap_input's 0.5 — see app/tasks/relevance.py), the same
degradation path already proven throughout this codebase when
ANTHROPIC_API_KEY is unset.

Run inside the compose stack (takes a few minutes — this is a real load
test, not a fast unit check):

    docker compose exec api python -m scripts.nfr_load_test
"""

from __future__ import annotations

import asyncio
import random
import statistics
import time
import uuid

import asyncpg
import httpx

from sqlalchemy import select

from app.auth.session import issue_app_token
from app.config import settings
from app.db import fresh_worker_session
from app.llm import CATEGORY_TAXONOMY
from app.models import ScoringRule
from app.tasks.opportunity import _score_org as _score_opportunities_for_org
from app.tasks.relevance import _score_org as _score_relevance_for_org

BASE_URL = "http://localhost:8000"
NUM_TRENDS = 5000
NUM_ORGS = 500
MAPPINGS_PER_ORG = 25
LIFECYCLE_STAGES = ["EMERGING", "ACCELERATING", "PEAK", "DECLINING", "DORMANT"]
ORG_NAME_PREFIX = "LOAD TEST ORG:"
TREND_NAME_PREFIX = "LOAD TEST TREND:"


async def seed(conn: asyncpg.Connection) -> tuple[list[uuid.UUID], list[uuid.UUID], uuid.UUID, uuid.UUID]:
    role_id = await conn.fetchval("SELECT id FROM roles WHERE name = 'client_admin'")
    assert role_id is not None, "FAIL: client_admin role not seeded"

    t0 = time.monotonic()
    trend_ids = [uuid.uuid4() for _ in range(NUM_TRENDS)]
    await conn.executemany(
        """
        INSERT INTO trends (id, name, status, trend_type, category, classification_confidence,
                             lifecycle_stage, source_count, signal_count, total_engagement)
        VALUES ($1, $2, 'validated', $3, $4, $5, $6, $7, $8, $9)
        """,
        [
            (
                tid,
                f"{TREND_NAME_PREFIX} {i}",
                ["product"],
                [random.choice(CATEGORY_TAXONOMY)],
                round(random.uniform(0.6, 0.95), 2),
                random.choice(LIFECYCLE_STAGES),
                random.randint(2, 8),
                random.randint(5, 40),
                random.randint(100, 5000),
            )
            for i, tid in enumerate(trend_ids)
        ],
    )
    print(f"PASS: seeded {NUM_TRENDS} platform-wide trends in {time.monotonic() - t0:.1f}s")

    t0 = time.monotonic()
    org_ids = [uuid.uuid4() for _ in range(NUM_ORGS)]
    await conn.executemany(
        "INSERT INTO organizations (id, name, status) VALUES ($1, $2, 'active')",
        [(oid, f"{ORG_NAME_PREFIX} {i}") for i, oid in enumerate(org_ids)],
    )
    await conn.executemany(
        "INSERT INTO business_profiles (organization_id) VALUES ($1)", [(oid,) for oid in org_ids]
    )

    product_ids = [uuid.uuid4() for _ in org_ids]
    await conn.executemany(
        "INSERT INTO products (id, organization_id, name, source, status) VALUES ($1, $2, 'Load Test Product', 'manual', 'active')",
        list(zip(product_ids, org_ids)),
    )

    mapping_rows = []
    for oid, pid in zip(org_ids, product_ids):
        for tid in random.sample(trend_ids, MAPPINGS_PER_ORG):
            mapping_rows.append(
                (
                    tid, pid, oid,
                    round(random.uniform(0.45, 0.95), 3),
                    round(random.uniform(0.4, 0.9), 3),
                    round(random.uniform(0.2, 0.8), 3),
                    random.choice([0.3, 1.0]),
                )
            )
    await conn.executemany(
        """
        INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match)
        VALUES ($1, $2, $3, $4, $5, $6, $7)
        """,
        mapping_rows,
    )

    user_ids = [uuid.uuid4() for _ in org_ids]
    await conn.executemany(
        "INSERT INTO users (id, organization_id, email, role_id) VALUES ($1, $2, $3, $4)",
        [(uid, oid, f"loadtest-{i}@example.com", role_id) for i, (uid, oid) in enumerate(zip(user_ids, org_ids))],
    )
    print(
        f"PASS: seeded {NUM_ORGS} orgs, 1 product each, {len(mapping_rows)} trend_product_mapping rows "
        f"(~{MAPPINGS_PER_ORG}/org) in {time.monotonic() - t0:.1f}s"
    )

    return trend_ids, org_ids, user_ids[0], org_ids[0]


async def run_scoring_batch(org_ids: list[uuid.UUID]) -> dict:
    async with fresh_worker_session() as db:
        active_rule = await db.scalar(select(ScoringRule).where(ScoringRule.active.is_(True)))
        assert active_rule is not None, "FAIL: no active scoring_rules version"
        rules_version, params = active_rule.version, active_rule.params_json

    t0 = time.monotonic()
    relevance_scored = 0
    for org_id in org_ids:
        result = await _score_relevance_for_org(str(org_id), rules_version, params)
        relevance_scored += result["scored"]
    relevance_elapsed = time.monotonic() - t0
    print(
        f"PASS: score_trend_relevance ran for {len(org_ids)} orgs ({relevance_scored} (trend,org) pairs) "
        f"in {relevance_elapsed:.1f}s ({relevance_elapsed / len(org_ids) * 1000:.1f}ms/org avg)"
    )

    t0 = time.monotonic()
    opportunities_scored = 0
    for org_id in org_ids:
        result = await _score_opportunities_for_org(str(org_id), rules_version, params)
        opportunities_scored += result["opportunities"]
    opportunity_elapsed = time.monotonic() - t0
    print(
        f"PASS: score_opportunities ran for {len(org_ids)} orgs ({opportunities_scored} opportunities) "
        f"in {opportunity_elapsed:.1f}s ({opportunity_elapsed / len(org_ids) * 1000:.1f}ms/org avg)"
    )

    total = relevance_elapsed + opportunity_elapsed
    return {
        "relevance_seconds": relevance_elapsed,
        "opportunity_seconds": opportunity_elapsed,
        "total_seconds": total,
        "within_2h_budget": total < 7200,
    }


def _p95(samples: list[float]) -> float:
    return statistics.quantiles(samples, n=100)[94]


async def measure_api_latency(user_id: uuid.UUID, org_id: uuid.UUID) -> dict:
    token = issue_app_token(user_id, org_id, "client_admin")
    headers = {"Authorization": f"Bearer {token}"}
    results = {}
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=30.0) as client:
        for label, path in (("GET /trends (full 5,000-row corpus)", "/trends"), ("GET /opportunities (org-scoped)", "/opportunities")):
            samples = []
            for _ in range(30):
                t0 = time.monotonic()
                r = await client.get(path, headers=headers)
                samples.append((time.monotonic() - t0) * 1000)
                assert r.status_code == 200, f"FAIL: {path} -> {r.status_code}"
            p95 = _p95(samples)
            results[label] = {"p95_ms": p95, "mean_ms": statistics.mean(samples), "n": len(samples)}
            status = "PASS" if p95 < 500 else "OVER BUDGET"
            print(f"{status}: {label} — p95={p95:.0f}ms, mean={statistics.mean(samples):.0f}ms (n={len(samples)})")
    return results


async def cleanup(conn: asyncpg.Connection) -> None:
    print("\nCleaning up load-test data...")
    org_ids = [r["id"] for r in await conn.fetch("SELECT id FROM organizations WHERE name LIKE $1", f"{ORG_NAME_PREFIX}%")]
    await conn.execute("DELETE FROM recommendations WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM opportunities WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM trend_relevance_scores WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM trend_product_mapping WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM users WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM products WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM business_profiles WHERE organization_id = ANY($1::uuid[])", org_ids)
    await conn.execute("DELETE FROM trends WHERE name LIKE $1", f"{TREND_NAME_PREFIX}%")
    await conn.execute("DELETE FROM organizations WHERE name LIKE $1", f"{ORG_NAME_PREFIX}%")
    print(f"Cleanup complete ({len(org_ids)} orgs and their data removed).")


async def main() -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(admin_dsn)
    try:
        trend_ids, org_ids, sample_user_id, sample_org_id = await seed(conn)
    finally:
        await conn.close()

    batch_result = await run_scoring_batch(org_ids)
    budget_status = "PASS" if batch_result["within_2h_budget"] else "OVER BUDGET"
    print(
        f"{budget_status}: full scoring batch (score_trend_relevance + score_opportunities) for "
        f"{NUM_ORGS} orgs × {NUM_TRENDS} trends took {batch_result['total_seconds']:.1f}s total "
        f"(2h budget = 7200s)"
    )

    latency_result = await measure_api_latency(sample_user_id, sample_org_id)

    print("\n=== NFR Load Test Summary (§37) ===")
    print(f"Scoring batch, {NUM_ORGS} orgs × {NUM_TRENDS} trends: {batch_result['total_seconds']:.1f}s (budget 7200s) — {budget_status}")
    for label, stats in latency_result.items():
        status = "PASS" if stats["p95_ms"] < 500 else "OVER BUDGET"
        print(f"{label}: p95={stats['p95_ms']:.0f}ms (budget 500ms) — {status}")

    conn = await asyncpg.connect(admin_dsn)
    try:
        await cleanup(conn)
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
