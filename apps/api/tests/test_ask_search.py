"""Ask's search (app/ask_search.py, GET /ask/search): meaning and keywords over the knowledge index, merged by reciprocal rank,
no model call, and only the cards the signed-in client may read."""

import uuid

import httpx
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import ask_search
from app.auth.session import issue_app_token
from app.config import settings
from app.db import set_tenant
from app.routers import ask as ask_router


def unit(*hot: int) -> list[float]:
    """A normalised vector with weight on the given dimensions."""
    vector = [0.0] * 384
    for i in hot:
        vector[i] = 1.0
    norm = len(hot) ** 0.5
    return [v / norm for v in vector]


class FixedQuery:
    """Embeds every query as the same vector, so a test decides what is near it."""

    def __init__(self, vector):
        self.vector = vector

    async def embed_query(self, text):
        return self.vector


@pytest.fixture(autouse=True)
async def empty_index(admin_conn):
    await admin_conn.execute("DELETE FROM knowledge_chunks")
    yield
    await admin_conn.execute("DELETE FROM knowledge_chunks")


async def chunk(admin_conn, title, body, vector, source_type="trend", org=None):
    source_id = str(uuid.uuid4())
    await admin_conn.execute(
        "INSERT INTO knowledge_chunks (source_type, source_id, organization_id, title, body, url, embed_hash, embedding) "
        "VALUES ($1, $2, $3, $4, $5, $6, 'h', $7::vector)",
        source_type, source_id, org, title, body, f"/{source_type}s/{source_id}", str(vector))
    return source_id


async def search_as(org, query, vector):
    engine = create_async_engine(settings.database_url)  # app_user: RLS applies
    try:
        async with async_sessionmaker(engine)() as db:
            await set_tenant(db, str(org))
            return await ask_search.search(db, query, vector)
    finally:
        await engine.dispose()


async def test_a_card_found_both_by_meaning_and_by_words_ranks_first(admin_conn, make_org):
    org = await make_org()
    both = await chunk(admin_conn, "Matcha Everything", "Matcha lattes and powders keep rising", unit(0, 1))
    meaning = await chunk(admin_conn, "Green Tea Rituals", "Slow tea at home", unit(0))
    words = await chunk(admin_conn, "Cafe menus", "A matcha croissant", unit(7))

    results = await search_as(org, "matcha", unit(0))

    assert [r.source_id for r in results][:1] == [both]
    assert {meaning, words} <= {r.source_id for r in results}
    assert results[0].url == f"/trends/{both}" and results[0].similarity > 0.5


async def test_a_brand_name_finds_the_list_that_names_it_even_when_its_meaning_is_farthest(admin_conn, make_org):
    org = await make_org()
    for i in range(5):
        await chunk(admin_conn, f"Drinkware trend {i}", "Insulated bottles", unit(0, i + 1))
    stanley = await chunk(admin_conn, "Amazon best sellers: Kitchen", "1. Stanley Quencher H2.0 40oz", unit(200), "bestseller")

    results = await search_as(org, "stanley quencher", unit(0))

    assert results[0].source_id == stanley


async def test_hinglish_words_match_as_written_in_india(admin_conn, make_org, monkeypatch):
    monkeypatch.setattr(settings, "market", "IN")
    org = await make_org()
    await chunk(admin_conn, "Wireless audio", "Bluetooth headphones", unit(0))
    sasta = await chunk(admin_conn, "Budget earbuds", "Sasta wireless earbuds under 999, best price in india", unit(300))

    results = await search_as(org, "sasta earbuds", unit(0))

    assert results[0].source_id == sasta


async def test_another_clients_product_is_never_found_even_as_the_best_match(admin_conn, make_org):
    org_a, org_b = await make_org(), await make_org()
    theirs = await chunk(admin_conn, "Trail Vest", "Running vest, 5 litres", unit(0), "product", org_a)
    mine = await chunk(admin_conn, "Dog Raincoat", "Running in the rain with your dog", unit(0, 9), "product", org_b)
    market = await chunk(admin_conn, "Run Club Culture", "Running clubs", unit(0, 8))

    found = {r.source_id for r in await search_as(org_b, "running vest", unit(0))}

    assert theirs not in found and {mine, market} <= found


async def user_token(admin_conn, org):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_admin'), $2) RETURNING id",
        org, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return issue_app_token(uid, org, "client_admin")


async def test_the_endpoint_answers_signed_in_clients_with_links_and_refuses_the_rest(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(ask_router, "get_embedding_client", lambda: FixedQuery(unit(0)))
    org = await make_org()
    trend = await chunk(admin_conn, "Run Club Culture", "Running clubs", unit(0))
    headers = {"Authorization": f"Bearer {await user_token(admin_conn, org)}"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        ok = await client.get("/ask/search", params={"q": "run club"}, headers=headers)
        anonymous = await client.get("/ask/search", params={"q": "run club"})
        empty = await client.get("/ask/search", params={"q": " "}, headers=headers)

    assert ok.status_code == 200
    first = ok.json()[0]
    assert (first["source_type"], first["title"], first["url"]) == ("trend", "Run Club Culture", f"/trends/{trend}")
    assert "Running clubs" in first["snippet"]
    assert anonymous.status_code in (401, 403)
    assert empty.status_code == 422
