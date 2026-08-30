"""Sprint 0 follow-up: proves LocalEmbeddingClient (app/llm.py) actually
loads BAAI/bge-small-en-v1.5 and produces usable vectors, since it's the
one part of the LLM layer that's real rather than a NotImplementedError
stub.

Checks:
1. embed_document() returns a 384-dim float vector (bge-small's known dim).
2. Vectors are normalized (normalize_embeddings=True) — norm ~= 1.0, which
   is what pgvector cosine-similarity comparisons in dedup_trends (§13)
   and trend_product_mapping (§17) assume.
3. embed_query() actually applies the query-side instruction prefix and
   therefore differs from embed_document() on identical text — silently
   sharing one code path here is exactly the asymmetry bug the module
   docstring warns about.
4. Two near-duplicate documents embed closer to each other than to an
   unrelated document — a basic sanity check that the model is doing
   something meaningful, not just returning noise.

Run from apps/api, against a running environment (no DB/network needed —
this only exercises the local model):

    python -m scripts.embedding_smoke_test

Or inside the compose stack:

    docker compose -f infra/docker-compose.yml exec api python -m scripts.embedding_smoke_test
"""

import asyncio
import math

from app.llm import get_embedding_client


def _norm(vec: list[float]) -> float:
    return math.sqrt(sum(x * x for x in vec))


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return dot / (_norm(a) * _norm(b))


async def main() -> None:
    client = get_embedding_client()

    doc_vec = await client.embed_document("Insulated stainless steel water bottle for trail running")
    assert len(doc_vec) == 384, f"FAIL: expected 384 dims, got {len(doc_vec)}"
    print(f"PASS: embed_document() returns a {len(doc_vec)}-dim vector")

    norm = _norm(doc_vec)
    assert math.isclose(norm, 1.0, abs_tol=1e-3), f"FAIL: expected unit-normalized vector, norm={norm}"
    print(f"PASS: vector is unit-normalized (norm={norm:.4f})")

    query_vec = await client.embed_query("Insulated stainless steel water bottle for trail running")
    assert doc_vec != query_vec, (
        "FAIL: embed_document() and embed_query() returned identical vectors for identical "
        "text — the query-side instruction prefix isn't being applied (see module docstring "
        "on the asymmetry bug this is meant to catch)"
    )
    print("PASS: embed_query() differs from embed_document() on identical input (prefix applied)")

    near_dup_vec = await client.embed_document("Stainless steel insulated water bottle, great for trail runs")
    unrelated_vec = await client.embed_document("Men's cotton crewneck t-shirt, three-pack")

    sim_near = _cosine(doc_vec, near_dup_vec)
    sim_unrelated = _cosine(doc_vec, unrelated_vec)
    assert sim_near > sim_unrelated, (
        f"FAIL: near-duplicate similarity ({sim_near:.4f}) was not higher than unrelated "
        f"similarity ({sim_unrelated:.4f}) — model isn't separating meaning"
    )
    print(
        f"PASS: near-duplicate similarity ({sim_near:.4f}) > unrelated similarity "
        f"({sim_unrelated:.4f})"
    )

    print("\nAll embedding smoke tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
