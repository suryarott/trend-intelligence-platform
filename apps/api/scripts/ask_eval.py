"""Ask eval (docs/RAG_PLAN.md, "How we know it works"). Run INSIDE an api container, read-only:
    docker exec -i <api> python scripts/ask_eval.py retrieval     # no model calls
    docker exec -i <api> python scripts/ask_eval.py answers       # one model call per question that passes the word check

Scores eval/ask_golden_<market>.json against the live index with the same code POST /ask runs (search, word check, citations),
but writes nothing: no ask_logs row, and the transaction is read-only. Catalogue questions run as their organisation (RLS).
- retrieval: an expected source in the top 8, and whether the word check lets the question through; unanswerable questions
  must be stopped by it.
- answers: also asks the model, then counts cited sentences, made-up citations, and latency.
"""
import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")
from sqlalchemy import text  # noqa: E402

from app.ask_answer import SOURCE_CHARS, SOURCES, cite, content_words, grounded  # noqa: E402
from app.ask_search import search  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import admin_engine, fresh_worker_session, set_tenant  # noqa: E402
from app.llm import get_embedding_client, get_llm_client, llm_job  # noqa: E402

MODE = sys.argv[1] if len(sys.argv) > 1 else "retrieval"
GOLDEN = Path(__file__).resolve().parent.parent / "eval" / f"ask_golden_{'in' if settings.market == 'IN' else 'us'}.json"


def hit(expect: list[str], cards) -> bool:
    titles = [c.title.lower() for c in cards]
    return any(e.lower() in t for e in expect for t in titles)


async def org_ids(prefixes: set[str]) -> dict[str, str]:
    async with admin_engine.connect() as conn:
        rows = (await conn.execute(text("SELECT id::text FROM organizations"))).scalars().all()
    found = {p: [r for r in rows if r.startswith(p)] for p in prefixes}
    missing = [p for p, m in found.items() if len(m) != 1]
    if missing:
        raise SystemExit(f"organisation prefix not found or ambiguous: {missing}")
    return {p: m[0] for p, m in found.items()}


async def one(item: dict, orgs: dict[str, str], embedder, llm) -> dict:
    started = time.monotonic()
    async with fresh_worker_session() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        if item.get("org"):
            await set_tenant(db, orgs[item["org"]])
        cards = await search(db, item["q"], await embedder.embed_query(item["q"]), SOURCES)
        await db.rollback()
    shown = grounded(content_words(item["q"]), cards)
    row = {"q": item["q"], "kind": item["kind"], "hit": hit(item["expect"], cards) if item["expect"] else None,
           "passed": bool(shown), "words": content_words(item["q"]), "top": [c.title[:40] for c in cards[:3]]}
    if MODE == "answers" and shown:
        with llm_job("ask"):
            sentences = await llm.answer_question(item["q"], [(c.title, c.body[:SOURCE_CHARS]) for c in shown])
        kept = cite(sentences, len(shown))
        row |= {"sentences": len(sentences), "cited": len(kept),
                "bad_citations": sum(1 for _, ns in sentences for n in ns if not 1 <= n <= len(shown))}
    row["ms"] = int((time.monotonic() - started) * 1000)
    return row


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n // d if d else 0}%)"


async def main() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    orgs = await org_ids({g["org"] for g in golden if g.get("org")})
    embedder = await asyncio.to_thread(get_embedding_client)
    llm = get_llm_client() if MODE == "answers" else None
    rows = [await one(g, orgs, embedder, llm) for g in golden]

    answerable = [r for r in rows if r["kind"] != "none"]
    unanswerable = [r for r in rows if r["kind"] == "none"]
    print(f"{settings.market} {MODE}: {len(rows)} questions")
    print(" retrieval: expected source in top 8:", pct(sum(r["hit"] for r in answerable), len(answerable)))
    for kind in ("market", "catalogue", "hinglish"):
        group = [r for r in answerable if r["kind"] == kind]
        if group:
            print(f"   {kind}: top 8 {pct(sum(r['hit'] for r in group), len(group))}, word check passed {pct(sum(r['passed'] for r in group), len(group))}")
    print(" word check passed, answerable:", pct(sum(r["passed"] for r in answerable), len(answerable)))
    print(" word check stopped, unanswerable:", pct(sum(not r["passed"] for r in unanswerable), len(unanswerable)))
    if MODE == "answers":
        asked = [r for r in rows if "cited" in r]
        print(" answered with citations:", pct(sum(r["cited"] > 0 for r in asked if r["kind"] != "none"), len(answerable)),
              "| model calls:", len(asked), "| made-up citations:", sum(r["bad_citations"] for r in asked),
              "| unanswerable that got an answer:", sum(r.get("cited", 0) > 0 for r in unanswerable))
        ms = sorted(r["ms"] for r in asked) or [0]
        print(f" latency of answered questions: p50 {ms[len(ms) // 2]} ms, p95 {ms[min(len(ms) - 1, int(len(ms) * 0.95))]} ms")
    print(" misses:")
    for r in rows:
        bad = (r["kind"] == "none" and r["passed"]) or (r["kind"] != "none" and not (r["hit"] and r["passed"])) \
            or (MODE == "answers" and r["kind"] != "none" and r.get("cited", 0) == 0)
        if bad:
            print(f"  [{r['kind']}] {r['q']!r} hit={r['hit']} passed={r['passed']} cited={r.get('cited')} words={r['words']} top={r['top']}")


asyncio.run(main())
