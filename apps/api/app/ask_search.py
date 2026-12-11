"""Ask's search (docs/RAG_PLAN.md, phase 2): the knowledge index (app/knowledge.py) searched two ways and merged, no model call.

- Meaning: the nearest cards to the query's vector (HNSW, cosine).
- Words: cards containing any of the query's words, tokenised by Postgres exactly as the index was ('simple': no stemming), so a
  brand name or a Hinglish word ("sasta") matches as written.

Each list keeps its top POOL; a card's score is the sum of 1 / (RRF_K + its rank) over the lists it is in (reciprocal rank
fusion), so a card found both ways beats one found only one way. RLS on knowledge_chunks keeps another client's products out:
run this on a session with the client set as tenant.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

POOL = 20
RRF_K = 60
SNIPPET_CHARS = 300

_SEARCH = text(
    """
    WITH meaning AS (
        SELECT id, distance, row_number() OVER (ORDER BY distance) AS rank FROM (
            SELECT id, embedding <=> CAST(:vector AS vector) AS distance FROM knowledge_chunks ORDER BY distance LIMIT :pool
        ) nearest
    ), words AS (
        SELECT id, row_number() OVER (ORDER BY score DESC, id) AS rank FROM (
            SELECT c.id, ts_rank_cd(c.tsv, q.query) AS score
            FROM knowledge_chunks c,
                 (SELECT to_tsquery('simple', string_agg(quote_literal(lexeme), ' | ')) AS query
                  FROM unnest(to_tsvector('simple', :query))) q
            WHERE c.tsv @@ q.query ORDER BY score DESC LIMIT :pool
        ) matching
    )
    SELECT c.id, c.source_type, c.source_id, c.title, c.body, left(c.body, :snippet) AS snippet, c.url, c.published_at,
           coalesce(1.0 / (:k + m.rank), 0) + coalesce(1.0 / (:k + w.rank), 0) AS score,
           1 - coalesce(m.distance, c.embedding <=> CAST(:vector AS vector)) AS similarity
    FROM knowledge_chunks c LEFT JOIN meaning m ON m.id = c.id LEFT JOIN words w ON w.id = c.id
    WHERE m.id IS NOT NULL OR w.id IS NOT NULL
    ORDER BY score DESC, similarity DESC
    LIMIT :limit
    """
)


async def search(db: AsyncSession, query: str, vector: list[float], limit: int = 8):
    """The `limit` best cards for `query` (whose embed_query vector is `vector`), best first, as rows: id, source_type, source_id,
    title, body, snippet, url, published_at, score, similarity (cosine, 0..1)."""
    # pgvector 0.8: keep scanning the HNSW graph past rows RLS hides, so the meaning list still fills up to POOL.
    await db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
    params = {"vector": str(vector), "query": query, "pool": POOL, "k": RRF_K, "snippet": SNIPPET_CHARS, "limit": limit}
    return (await db.execute(_SEARCH, params)).all()
