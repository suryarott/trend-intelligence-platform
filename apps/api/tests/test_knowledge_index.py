"""The knowledge index (app/knowledge.py, app/tasks/knowledge.py): the cards Ask will search, one per trend, recent news
article, best-seller list and client product, kept in step with their sources and fenced by organisation."""

import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import knowledge
from app.config import settings
from app.db import set_tenant
from app.tasks import knowledge as knowledge_task


class CountingEmbeddings:
    """Records every text it embeds; a one-hot vector per text is enough for the index."""

    def __init__(self):
        self.texts: list[str] = []

    async def embed_document(self, text: str) -> list[float]:
        self.texts.append(text)
        vector = [0.0] * 384
        vector[sum(map(ord, text)) % 384] = 1.0
        return vector


@pytest.fixture
def embedder(monkeypatch):
    fake = CountingEmbeddings()
    monkeypatch.setattr(knowledge_task, "get_embedding_client", lambda: fake)
    return fake


@pytest.fixture(autouse=True)
async def empty_index(admin_conn):
    await admin_conn.execute("DELETE FROM knowledge_chunks")
    yield
    await admin_conn.execute("DELETE FROM knowledge_chunks")


async def _chunks(admin_conn, source_type: str) -> dict[str, dict]:
    rows = await admin_conn.fetch(
        "SELECT source_id, organization_id, title, body, url FROM knowledge_chunks WHERE source_type = $1", source_type)
    return {r["source_id"]: dict(r) for r in rows}


def test_a_trend_card_says_what_the_trend_page_says_and_embeds_only_what_rarely_changes():
    trend_id = uuid.uuid4()
    trend = SimpleNamespace(id=trend_id, name="Run Club Culture", lifecycle_stage="growth", category=["sports_outdoors"],
                            trend_type=["lifestyle"], price_band="mid", signal_count=42, source_count=3)
    metric = SimpleNamespace(period_date=date(2026, 12, 9), signal_volume=12, velocity=0.35, source_breadth=3)

    card = knowledge.trend_card(trend, metric, samples=["Joined my first run club today"], sources=["youtube", "google_trends"])

    assert card.key == ("trend", str(trend_id))
    assert card.url == f"/trends/{trend_id}"
    assert card.title == "Run Club Culture"
    for fact in ("growth", "sports_outdoors", "lifestyle", "42 signals", "3 sources", "youtube", "google_trends",
                 "Joined my first run club today", "2026-12-09"):
        assert fact in card.body
    # Counts and stage move every day; re-embedding every trend for them would buy nothing, so the vector skips them.
    assert "Joined my first run club today" in card.embed_text and "42" not in card.embed_text and "growth" not in card.embed_text


async def test_an_unchanged_card_is_not_embedded_again_and_a_renamed_trend_is(admin_conn, make_trend, embedder):
    first = await make_trend("Matcha Everything", status="validated")
    second = await make_trend("Cold Plunge Tubs", status="validated")

    await knowledge_task.index_knowledge()
    embedded_first_run = len(embedder.texts)
    assert {str(first), str(second)} <= set(await _chunks(admin_conn, "trend"))

    await knowledge_task.index_knowledge()
    assert len(embedder.texts) == embedded_first_run

    await admin_conn.execute("UPDATE trends SET name = 'Matcha Lattes' WHERE id = $1", first)
    await knowledge_task.index_knowledge()
    renamed = embedder.texts[embedded_first_run:]
    assert len(renamed) == 1 and "Matcha Lattes" in renamed[0]
    assert (await _chunks(admin_conn, "trend"))[str(first)]["title"] == "Matcha Lattes"


async def test_a_merged_trend_leaves_the_index(admin_conn, make_trend, embedder):
    trend_id = await make_trend("Stanley Cup Dupes", status="validated")
    await knowledge_task.index_knowledge()
    assert str(trend_id) in await _chunks(admin_conn, "trend")

    await admin_conn.execute("UPDATE trends SET status = 'merged' WHERE id = $1", trend_id)
    await knowledge_task.index_knowledge()

    assert str(trend_id) not in await _chunks(admin_conn, "trend")


async def test_one_client_never_sees_another_clients_products(admin_conn, make_org, make_trend, embedder):
    org_a, org_b = await make_org(), await make_org()
    product_a = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, category) VALUES ($1, 'Trail Vest', 'sports_outdoors') RETURNING id", org_a)
    product_b = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, category) VALUES ($1, 'Dog Raincoat', 'pet_supplies') RETURNING id", org_b)
    trend_id = await make_trend("Run Club Culture", status="validated")

    await knowledge_task.index_knowledge()

    products = await _chunks(admin_conn, "product")
    assert products[str(product_a)]["organization_id"] == org_a and products[str(product_a)]["url"] == f"/products/{product_a}"
    assert products[str(product_b)]["organization_id"] == org_b

    engine = create_async_engine(settings.database_url)  # app_user: RLS applies
    try:
        async with async_sessionmaker(engine)() as db:
            async with db.begin():
                await set_tenant(db, str(org_b))
                seen = {(r[0], r[1]) for r in (await db.execute(text("SELECT source_type, source_id FROM knowledge_chunks"))).all()}
                assert ("product", str(product_b)) in seen and ("trend", str(trend_id)) in seen
                assert ("product", str(product_a)) not in seen
        async with async_sessionmaker(engine)() as db:
            await set_tenant(db, str(org_b))
            with pytest.raises(Exception, match="row-level security"):
                await db.execute(text(
                    "INSERT INTO knowledge_chunks (source_type, source_id, organization_id, title, body, embed_hash, embedding) "
                    "VALUES ('product', 'x', :org, 't', 'b', 'h', CAST(:vec AS vector))"), {"org": org_a, "vec": str([0.0] * 384)})
            await db.rollback()
    finally:
        await engine.dispose()


@pytest.mark.parametrize("market,own,other", [("US", "US", "IN"), ("IN", "IN", "US")])
async def test_a_best_seller_card_holds_the_latest_list_of_its_own_market_only(admin_conn, embedder, monkeypatch, market, own, other):
    monkeypatch.setattr(settings, "market", market)
    chart = f"bestsellers/test-{uuid.uuid4().hex[:8]}"
    today, last_week = date.today(), date.today() - timedelta(days=7)
    rows = [(own, today, 1, "Insulated Tumbler 40oz"), (own, today, 2, "Silicone Straw Set"),
            (own, last_week, 1, "Old Week Kettle"), (other, today, 1, "Other Market Blender")]
    for country, day, rank, title in rows:
        await admin_conn.execute(
            "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, "
            "price, currency, url, source) VALUES ('amazon', $1, $2, 'bestseller', $3, $4, $5, $6, 19.99, 'USD', $7, 'scraper')",
            country, day, chart, rank, f"P{rank}{country}{day:%d}", title, f"https://example.test/{rank}")
    try:
        await knowledge_task.index_knowledge()
        cards = await _chunks(admin_conn, "bestseller")
        card = cards[f"amazon:{chart}"]
        assert "1. Insulated Tumbler 40oz" in card["body"] and "2. Silicone Straw Set" in card["body"]
        assert "Old Week Kettle" not in card["body"]
        assert not any("Other Market Blender" in c["body"] for c in cards.values())
    finally:
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = $1", chart)


async def test_recent_news_is_indexed_with_its_own_link_and_old_news_is_not(admin_conn, embedder):
    now = datetime.now(timezone.utc)
    fresh_url, old_url = f"https://news.example.test/{uuid.uuid4()}", f"https://news.example.test/{uuid.uuid4()}"
    fresh = await admin_conn.fetchval(
        "INSERT INTO news_articles (source, title, url, summary, published_at) VALUES ('test', 'Matcha sales double', $1, "
        "'Cafes report matcha now outsells lattes.', $2) RETURNING id", fresh_url, now - timedelta(days=10))
    old = await admin_conn.fetchval(
        "INSERT INTO news_articles (source, title, url, published_at) VALUES ('test', 'Fidget spinners return', $1, $2) RETURNING id",
        old_url, now - timedelta(days=knowledge.NEWS_DAYS + 30))
    try:
        await knowledge_task.index_knowledge()
        news = await _chunks(admin_conn, "news")
        assert news[str(fresh)]["url"] == fresh_url and "outsells lattes" in news[str(fresh)]["body"]
        assert str(old) not in news
    finally:
        await admin_conn.execute("DELETE FROM news_articles WHERE url = ANY($1::text[])", [fresh_url, old_url])
