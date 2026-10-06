"""The junk trends from the 2026-10-03 screenshots: "learn golang" under "protein powder" and friends.
New ones are filtered at ingestion; the old ones are retired by the cleanup, and the Trends Explorer no longer
lists retired (merged) trends."""

import uuid
from types import SimpleNamespace

import pytest

from app.db import fresh_worker_session
from app.ingestion import common
from app.tasks import trend_cleanup

DASH = "—"


def rising(query, seed, growth):
    return f'"{query}" is a rising search query related to "{seed}" (Google Trends, US) {DASH} up {growth}% relative to the prior period.'


class FakeEmbedder:
    def __init__(self, seed):
        self.vector = [0.0] * 384
        self.vector[seed % 384] = 1.0

    async def embed_document(self, text):
        return self.vector


class FakeLLM:
    async def classify(self, text, taxonomy, *, multi_label=True, max_labels=None):
        junk = any(f'"{q}"' in text for q in ("lohan", "concerts"))
        return SimpleNamespace(labels=["unrelated" if junk else "related"], confidence=0.9)


@pytest.fixture
def fakes(monkeypatch):
    embedder = FakeEmbedder(uuid.uuid4().int)
    monkeypatch.setattr(common, "get_embedding_client", lambda: embedder)
    monkeypatch.setattr(common, "get_llm_client", lambda: FakeLLM())


async def ingest(tag, texts):
    items = [("google_trends", f"{tag}-{i}", text, 10) for i, text in enumerate(texts)]
    async with fresh_worker_session() as db:
        return await common.ingest_raw_signals(db, items)


async def clean(admin_conn, tag):
    trend_ids = [r["trend_id"] for r in await admin_conn.fetch("SELECT DISTINCT trend_id FROM raw_signals WHERE external_id LIKE $1 AND trend_id IS NOT NULL", f"{tag}-%")]
    await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")
    for tid in trend_ids:
        await admin_conn.execute("DELETE FROM trend_aliases WHERE trend_id = $1", tid)
        await admin_conn.execute("DELETE FROM trends WHERE id = $1", tid)


async def test_unrelated_rising_searches_are_filtered_when_they_arrive(admin_conn, fakes):
    tag = f"junk{uuid.uuid4().hex[:8]}"
    try:
        result = await ingest(tag, [
            rising("learn golang", "protein powder", 91350),  # breakout noise: dropped by the rule
            rising("lohan", "skincare routine", 250),  # judged unrelated by the model
            rising("creatine monohydrate", "protein powder", 350),  # judged related: kept
            rising("kashmir willow cricket bat", "cricket bat", 63850),  # shares a word: kept
            'Search interest in "protein powder" is at 42/100 relative to its own trailing 7 days (Google Trends, US).',  # not a rising search
        ])
        assert result["inserted"] == 5 and result["filtered_spam"] == 2
        spam = {r["external_id"]: r["is_spam"] for r in await admin_conn.fetch("SELECT external_id, is_spam FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")}
        assert [spam[f"{tag}-{i}"] for i in range(5)] == [True, True, False, False, False]
    finally:
        await clean(admin_conn, tag)


async def test_the_cleanup_retires_a_trend_made_only_of_junk_and_keeps_a_mixed_one(admin_conn, fakes):
    tag = f"cln{uuid.uuid4().hex[:8]}"
    texts = [
        rising("learn golang", "protein powder", 91350),  # 0: junk, alone in the junk trend
        rising("python tutorial", "protein powder", 89050),  # 1: junk, inside a trend that also holds a real signal
        rising("creatine monohydrate", "protein powder", 350),  # 2: real
        rising("whey isolate", "protein powder", 200),  # 3: real, not in a trend
    ]
    # Stored the way they were BEFORE the filter existed: not flagged as spam.
    for i, text in enumerate(texts):
        await admin_conn.execute(
            "INSERT INTO raw_signals (source, external_id, raw_text, language, is_spam) VALUES ('google_trends', $1, $2, 'en', false)", f"{tag}-{i}", text)
    junk_trend = await admin_conn.fetchval("INSERT INTO trends (name, status, source_count, signal_count) VALUES ($1, 'validated', 1, 1) RETURNING id", f"{tag} junk trend")
    mixed_trend = await admin_conn.fetchval("INSERT INTO trends (name, status, source_count, signal_count) VALUES ($1, 'validated', 1, 2) RETURNING id", f"{tag} mixed trend")
    await admin_conn.execute("UPDATE raw_signals SET trend_id = $1 WHERE external_id = $2", junk_trend, f"{tag}-0")
    await admin_conn.execute("UPDATE raw_signals SET trend_id = $1 WHERE external_id IN ($2, $3)", mixed_trend, f"{tag}-1", f"{tag}-2")
    try:
        result = await trend_cleanup.retire_unrelated_rising_signals()
        assert result["signals_flagged"] >= 2 and result["trends_retired"] >= 1

        junk = await admin_conn.fetchrow("SELECT status, signal_count, attributes FROM trends WHERE id = $1", junk_trend)
        assert junk["status"] == "merged" and junk["signal_count"] == 0 and "unrelated rising searches" in junk["attributes"]
        mixed = await admin_conn.fetchrow("SELECT status, signal_count FROM trends WHERE id = $1", mixed_trend)
        assert mixed["status"] == "validated" and mixed["signal_count"] == 1  # only the real signal is left
        flags = {r["external_id"]: r["is_spam"] for r in await admin_conn.fetch("SELECT external_id, is_spam FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")}
        assert flags == {f"{tag}-0": True, f"{tag}-1": True, f"{tag}-2": False, f"{tag}-3": False}

        again = await trend_cleanup.retire_unrelated_rising_signals()  # running it twice changes nothing more
        assert again["signals_flagged"] == 0 and again["trends_retired"] == 0
    finally:
        for trend_id in (junk_trend, mixed_trend):
            await admin_conn.execute("UPDATE raw_signals SET trend_id = NULL WHERE trend_id = $1", trend_id)
            await admin_conn.execute("DELETE FROM trends WHERE id = $1", trend_id)
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")


async def test_the_trends_explorer_does_not_list_merged_or_retired_trends(admin_conn, make_org):
    from fastapi import Response

    from app.auth.dependencies import CurrentUser
    from app.db import set_tenant
    from app.routers import trends as trends_router

    org_id = await make_org()
    name = f"explorer-check-{uuid.uuid4().hex[:8]}"
    live = await admin_conn.fetchval("INSERT INTO trends (name, status, signal_count) VALUES ($1, 'validated', 3) RETURNING id", f"{name} live")
    gone = await admin_conn.fetchval("INSERT INTO trends (name, status, signal_count) VALUES ($1, 'merged', 3) RETURNING id", f"{name} retired")
    try:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
            response = Response()
            listed = await trends_router.list_trends(response, None, None, None, name, 50, 0, user, db)
        assert [t.name for t in listed] == [f"{name} live"] and response.headers["X-Total-Count"] == "1"
    finally:
        await admin_conn.execute("DELETE FROM trends WHERE id = ANY($1)", [live, gone])

