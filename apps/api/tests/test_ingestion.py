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
    # The product scraper reads YouTube and Pinterest itself (migration 0096): it can't confirm Apify's reading of the same platform.
    assert distinct_source_families(["scrape_youtube_search", "apify_youtube"]) == {"youtube"}
    assert distinct_source_families(["scrape_pinterest_trends", "apify_pinterest"]) == {"pinterest"}
    assert source_family("scrape_amazon_charts") == "scrape_amazon_charts"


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
    # langdetect is unseeded and the random tag in each text sometimes reads as Afrikaans: one signal left unembedded drops the
    # cluster under trend_min_signals (CI run 48870764768). These tests are about clustering and naming, not the language filter.
    monkeypatch.setattr(common.langdetect, "detect", lambda text: "en")
    return embedder


@pytest.fixture
def no_llm(monkeypatch):
    def _raise():
        raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(detection, "get_llm_client", _raise)


class _Namer:
    """A stand-in model whose canonicalize answers come from a list, one per call, the last one repeated once the list runs out
    (another test's cluster may be named in the same run); records the prompts it was given."""

    def __init__(self, *answers):
        self.answers, self.prompts, self.last = list(answers), [], answers[-1]

    async def canonicalize(self, text):
        self.prompts.append(text)
        answer = self.last = self.answers.pop(0) if self.answers else self.last
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def namer(monkeypatch):
    def use(*answers):
        model = _Namer(*answers)
        monkeypatch.setattr(detection, "get_llm_client", lambda: model)
        return model
    return use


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


async def test_same_platform_via_two_connectors_does_not_confirm_itself(admin_conn, fake_embedder, namer):
    namer("Trail Running Shoes", "Trail Running Shoes")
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


@pytest.mark.parametrize("name, ok", [
    ("Trail Running Shoes", True), ("Bicycle Lighting and Visibility Gear", True), ("Protein", True),
    ("", False), ("   ", False), (None, False),
    ("One Two Three Four Five Six Seven", False),  # 7 words
    ("Instagram post: Thank you! We sincerely appreciate your support", False),
    ('"learn golang" is a rising search', False), ("r/HomeDecorating update", False), ("TikTok: Cork Yoga Mats", False),
])
def test_a_usable_trend_name_is_short_and_not_a_copied_post(name, ok):
    assert detection.usable_trend_name(name) is ok


async def test_an_unusable_name_is_asked_for_once_more_with_a_hint(namer):
    model = namer("Instagram post: Thank you for the support", "Treadmill Walking Pads")
    assert await detection.trend_name("Instagram post: Thank you! ...") == "Treadmill Walking Pads"
    assert len(model.prompts) == 2 and model.prompts[1].endswith(detection._NAME_RETRY_HINT) and model.prompts[0] == "Instagram post: Thank you! ..."


async def test_no_name_when_the_second_answer_is_still_unusable_or_the_model_fails(namer, no_llm):
    assert await detection.trend_name("anything") is None  # no model at all (no_llm)
    namer("A Title That Runs Far Too Long To Read", "Still: a copied post")
    assert await detection.trend_name("anything") is None
    model = namer(RuntimeError("LLM daily call limit reached"))
    assert await detection.trend_name("anything") is None and len(model.prompts) == 1  # a failure is not asked again


async def test_a_cluster_without_a_usable_name_waits_for_a_later_run_instead_of_taking_the_raw_text(admin_conn, fake_embedder, namer):
    tag = f"nam{uuid.uuid4().hex[:8]}"
    try:
        await _ingest(["reddit", "youtube", "reddit", "youtube", "reddit"], tag)
        namer(RuntimeError("model down"))
        result = await detection._detect_trends()
        assert result["unnamed"] >= 1
        assert await admin_conn.fetchval(
            "SELECT count(*) FROM raw_signals WHERE external_id LIKE $1 AND trend_id IS NOT NULL", f"{tag}-%") == 0  # still unclustered

        namer("Trail Running Shoes")  # the next run names it
        await detection._detect_trends()
        names = await admin_conn.fetch(
            "SELECT DISTINCT t.name FROM raw_signals s JOIN trends t ON t.id = s.trend_id WHERE s.external_id LIKE $1", f"{tag}-%")
        assert [r["name"] for r in names] == ["Trail Running Shoes"]
    finally:
        await _cleanup(admin_conn, tag)


async def test_signals_are_embedded_as_their_topic_words_and_stored_as_written(admin_conn, monkeypatch):
    """The embedding sees what a signal is about, not the platform label or the sentence around a search keyword (those
    frames made unrelated search signals look alike and folded most signals into one trend). raw_text is untouched."""
    seen = []

    class _Recorder:
        async def embed_document(self, text):
            seen.append(text)
            return [1.0] + [0.0] * 383

    monkeypatch.setattr(common, "get_embedding_client", lambda: _Recorder())
    tag = f"topic{uuid.uuid4().hex[:8]}"
    post = "TikTok: Adjustable dumbbell set review, the best home gym buy this year"
    interest = 'Search interest in "cork yoga mat" is at 40/100 relative to its own trailing 7 days (Google Trends, US).'
    try:
        async with fresh_worker_session() as db:
            await common.ingest_raw_signals(db, [("apify_tiktok", f"{tag}-1", post, 5), ("google_trends", f"{tag}-2", interest, 5)])
        assert sorted(seen) == ["Adjustable dumbbell set review, the best home gym buy this year", "cork yoga mat"]
        stored = {r["external_id"]: r["raw_text"] for r in await admin_conn.fetch(
            "SELECT external_id, raw_text FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")}
        assert stored == {f"{tag}-1": post, f"{tag}-2": interest}
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE external_id LIKE $1", f"{tag}-%")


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


async def test_a_new_month_of_search_volume_replaces_the_phrases_figure_instead_of_adding_a_second(admin_conn, fake_embedder):
    """The engine stages one row per phrase and month. A second live signal per phrase would add its searches to the trend's
    total_engagement again every month."""
    phrase = f"cork mat {uuid.uuid4().hex[:8]}"
    trend_id = uuid.uuid4()
    was = await admin_conn.fetchval("SELECT enabled FROM trend_sources WHERE name = 'dataforseo_keywords'")
    await admin_conn.execute("UPDATE trend_sources SET enabled = true WHERE name = 'dataforseo_keywords'")

    async def stage(external_id, searches):
        await admin_conn.execute(
            "INSERT INTO staged_raw_signals (source, external_id, raw_text, engagement) VALUES ('dataforseo_keywords', $1, $2, $3)",
            external_id, f'"{phrase}" gets an estimated {searches}/mo searches on Google (US) via DataForSEO.', searches)
        async with fresh_worker_session() as db:
            await ingest_staged_signals(db)
        return await admin_conn.fetch("SELECT * FROM raw_signals WHERE source = 'dataforseo_keywords' AND raw_text LIKE $1", f'"{phrase}"%')

    try:
        [first] = await stage(f"keyword-{phrase}", 1000)  # as stored before ids carried the month
        await admin_conn.execute("INSERT INTO trends (id, name, total_engagement) VALUES ($1, $2, 1500)", trend_id, phrase)
        await admin_conn.execute("UPDATE raw_signals SET trend_id = $1 WHERE id = $2", trend_id, first["id"])
        for month, searches in (("2026-12", 1200), ("2027-01", 900)):
            [row] = await stage(f"keyword-{phrase}-{month}", searches)
            assert row["id"] == first["id"] and row["engagement"] == searches and f" {searches}/mo" in row["raw_text"]
            assert row["observed_at"] > first["observed_at"] and row["ingested_at"] == first["ingested_at"]  # not a new mention
            assert await admin_conn.fetchval("SELECT total_engagement FROM trends WHERE id = $1", trend_id) == 500 + searches
    finally:
        await admin_conn.execute("DELETE FROM raw_signals WHERE raw_text LIKE $1", f'"{phrase}"%')
        await admin_conn.execute("DELETE FROM staged_raw_signals WHERE raw_text LIKE $1", f'"{phrase}"%')
        await admin_conn.execute("DELETE FROM trends WHERE id = $1", trend_id)
        await admin_conn.execute("UPDATE trend_sources SET enabled = $1 WHERE name = 'dataforseo_keywords'", was)


async def test_the_model_check_on_rising_searches_runs_a_few_at_a_time_and_only_for_new_ones(admin_conn, fake_embedder, monkeypatch):
    """One model call per new rising search made a batch of a few hundred take over ten minutes one at a time (found on the
    first production upload). They now run up to 4 at once; items already stored, spam and plain signals are not asked about."""
    import asyncio

    tag = f"rise{uuid.uuid4().hex[:8]}"
    rising = lambda i: (f'"{tag} gadget {i}" is a rising search query related to "trail shoes" (Google Trends, US) today up {100 + i}%')  # noqa: E731
    asked, in_flight, peak = [], [0], [0]

    async def judge(text):
        asked.append(text)
        in_flight[0] += 1
        peak[0] = max(peak[0], in_flight[0])
        await asyncio.sleep(0.05)
        in_flight[0] -= 1
        return int(text.split(f"{tag} gadget ")[1].split('"')[0]) % 2 == 0  # even numbers are "unrelated"

    monkeypatch.setattr(common, "looks_unrelated", judge)
    try:
        async with fresh_worker_session() as db:
            await common.ingest_raw_signals(db, [("google_trends", f"{tag}-0", rising(0), 1)])  # already stored when the batch arrives
        asked.clear()
        batch = [("google_trends", f"{tag}-{i}", rising(i), 1) for i in range(0, 9)]
        batch += [("reddit", f"{tag}-spam", "!!!", 1), ("reddit", f"{tag}-plain", f"Shoppers keep asking about {tag} trail running shoes", 1)]
        async with fresh_worker_session() as db:
            result = await common.ingest_raw_signals(db, batch)
        assert sorted(asked) == sorted(rising(i) for i in range(1, 9))  # the stored one, the spam and the plain signal were not asked
        assert 1 < peak[0] <= common._JUDGE_CONCURRENCY
        assert result["skipped_existing"] == 1 and result["inserted"] == 10
        flagged = {r["external_id"] for r in await admin_conn.fetch("SELECT external_id FROM raw_signals WHERE external_id LIKE $1 AND is_spam", f"{tag}-%")}
        assert flagged == {f"{tag}-{i}" for i in (0, 2, 4, 6, 8)} | {f"{tag}-spam"}  # 0 was stored (and judged) first
    finally:
        await _cleanup(admin_conn, tag)


async def test_the_removed_sources_are_gone_from_admin_and_no_longer_picked_up(admin_conn):
    """2026-12-25 (migration 0122): nothing collects these any more, and Admin -> Sources offers no switch for them."""
    from app.ingestion.sources import ENGINE_SOURCES
    removed = ["apify_reddit", "apify_x", "apify_pinterest", "apify_threads", "seed_list_editorial", "seed_list_industry_newsletter"]
    assert await admin_conn.fetchval("SELECT count(*) FROM trend_sources WHERE name = ANY($1)", removed) == 0
    assert not set(removed) & set(ENGINE_SOURCES)
    assert await admin_conn.fetchval("SELECT count(*) FROM trend_sources WHERE name = ANY($1)", ["apify_instagram", "apify_tiktok", "scrape_pinterest_trends"]) == 3
