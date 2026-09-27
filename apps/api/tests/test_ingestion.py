"""Signal ingestion: source families (BR-001) and migration 0037's evidence
carried from staged_raw_signals into raw_signals."""

import uuid
from datetime import datetime, timezone

import pytest

from app.ingestion import common
from app.ingestion.sources import distinct_source_families, source_family
from app.tasks import detection
from app.tasks.staged_ingestion import ingest_staged_signals
from app.db import fresh_worker_session


def test_source_families():
    assert source_family("apify_reddit") == source_family("reddit") == "reddit"
    assert source_family("apify_youtube") == "youtube"
    assert source_family("dataforseo_keywords") == "keyword_planner"
    assert source_family("apify_tiktok") == "apify_tiktok"
    assert distinct_source_families(["reddit", "apify_reddit", "youtube", "apify_youtube"]) == {"reddit", "youtube"}


class _FakeEmbedder:
    """Same vector for every text, so all test signals form one cluster;
    avoids downloading the real embedding model in CI."""

    def __init__(self, seed: int):
        self.vector = [0.0] * 384
        self.vector[seed % 384] = 1.0

    async def embed_document(self, text):
        return self.vector


@pytest.fixture
def fake_embedder(monkeypatch):
    embedder = _FakeEmbedder(uuid.uuid4().int)
    monkeypatch.setattr(common, "get_embedding_client", lambda: embedder)
    return embedder


@pytest.fixture
def no_llm(monkeypatch):
    def _raise():
        raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(detection, "get_llm_client", _raise)


async def _ingest(sources, tag):
    items = [
        (source, f"{tag}-{i}", f"Shoppers keep asking about {tag} trail running shoes number {i}", 10)
        for i, source in enumerate(sources)
    ]
    async with fresh_worker_session() as db:
        return await common.ingest_raw_signals(db, items)


async def _cleanup(admin_conn, tag):
    trend_ids = [r["trend_id"] for r in await admin_conn.fetch(
        "SELECT DISTINCT trend_id FROM raw_signals WHERE external_id LIKE $1 AND trend_id IS NOT NULL", f"{tag}-%")]
    await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")
    for trend_id in trend_ids:
        await admin_conn.execute("DELETE FROM trend_aliases WHERE trend_id = $1", trend_id)
        await admin_conn.execute("DELETE FROM trends WHERE id = $1", trend_id)


async def test_same_platform_via_two_connectors_does_not_confirm_itself(admin_conn, fake_embedder, no_llm):
    tag = f"fam{uuid.uuid4().hex[:8]}"
    try:
        # Five signals, but only one real platform (Reddit via two paths).
        await _ingest(["reddit", "apify_reddit", "reddit", "apify_reddit", "apify_reddit"], tag)
        await detection._detect_trends()
        assert await admin_conn.fetchval(
            "SELECT count(*) FROM raw_signals WHERE external_id LIKE $1 AND trend_id IS NOT NULL", f"{tag}-%") == 0

        # A genuinely independent platform confirms it.
        await _ingest(["youtube"], f"{tag}-yt")
        await detection._detect_trends()
        row = await admin_conn.fetchrow(
            "SELECT t.source_count, t.signal_count FROM raw_signals s JOIN trends t ON t.id = s.trend_id "
            "WHERE s.external_id LIKE $1 LIMIT 1", f"{tag}-%")
        assert row is not None and row["source_count"] == 2 and row["signal_count"] == 6
    finally:
        await _cleanup(admin_conn, tag)


async def test_staged_evidence_reaches_raw_signals(admin_conn, fake_embedder):
    ext = f"ev-{uuid.uuid4().hex[:8]}"
    published = datetime(2026, 9, 25, 12, tzinfo=timezone.utc)
    await admin_conn.execute("UPDATE trend_sources SET enabled = true WHERE name = 'apify_tiktok'")
    try:
        await admin_conn.execute(
            "INSERT INTO staged_raw_signals (source, external_id, raw_text, engagement, url, published_at, query, "
            "metrics, collector, collector_run_id, query_set_version) VALUES ('apify_tiktok', $1, "
            "'TikTok: these recovery sandals are everywhere this week', 42, 'https://www.tiktok.com/@a/video/1', "
            "$2, 'recovery sandals', '{\"likes\": 40, \"shares\": 2}', 'clockworks/tiktok-scraper', 'RUN9', '2026-09-27.1')",
            ext, published,
        )
        async with fresh_worker_session() as db:
            await ingest_staged_signals(db)
        row = await admin_conn.fetchrow(
            "SELECT url, published_at, query, metrics, collector, collector_run_id, query_set_version, observed_at "
            "FROM raw_signals WHERE external_id = $1", ext)
        assert row["url"] == "https://www.tiktok.com/@a/video/1" and row["published_at"] == published
        assert row["query"] == "recovery sandals" and row["collector_run_id"] == "RUN9"
        assert row["collector"] == "clockworks/tiktok-scraper" and row["query_set_version"] == "2026-09-27.1"
        assert '"likes": 40' in row["metrics"] and row["observed_at"] is not None
    finally:
        await admin_conn.execute("UPDATE trend_sources SET enabled = false WHERE name = 'apify_tiktok'")
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id = $1", ext)
        await admin_conn.execute("DELETE FROM staged_raw_signals WHERE external_id = $1", ext)
