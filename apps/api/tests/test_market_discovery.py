"""Market discovery categories (app/market_discovery.py, /market-discovery): a client adds, lists and removes the categories it explores;
each is a hidden market idea that the collectors search before the industry ideas and the upside list reads, in both markets; one client
never sees or removes another's; viewers cannot change them; the limit and bad phrases are refused with a reason."""

import json
import uuid

import httpx
import pytest

from app import market_discovery
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.tasks.client_keywords import publish_client_seed_keywords
from tests.test_switches import user_token
from tests.test_upside import add_listing, read


class FakeEmbeddings:
    async def embed_document(self, text):
        return [1.0] + [0.0] * 383


@pytest.fixture(autouse=True)
def no_embedding_calls(monkeypatch):
    monkeypatch.setattr(market_discovery, "get_embedding_client", lambda: FakeEmbeddings())


@pytest.mark.parametrize("raw, phrase", [("  Air   Fryer ", "air fryer"), ("Cotton SAREE!", "cotton saree"), ("kids' rain-boots & hats", "kids' rain-boots & hats")])
def test_a_category_is_kept_as_a_clean_search_phrase(raw, phrase):
    assert market_discovery.clean_category(raw) == phrase


@pytest.mark.parametrize("raw", ["", "  ", "ab", "123 456", "one two three four five six seven", "x" * 61])
def test_what_is_not_a_short_search_phrase_is_refused(raw):
    with pytest.raises(market_discovery.CategoryError):
        market_discovery.clean_category(raw)


def headers(token):
    return {"Authorization": f"Bearer {token}"}


async def test_a_client_adds_lists_and_removes_categories_and_another_client_never_sees_them(admin_conn, make_org, asgi_app):
    a, b = await make_org(), await make_org()
    _, token_a = await user_token(admin_conn, a, "client_admin")
    _, token_b = await user_token(admin_conn, b, "client_admin")
    _, viewer = await user_token(admin_conn, a, "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        added = await client.post("/market-discovery/categories", json={"phrase": "Air Fryer"}, headers=headers(token_a))
        assert added.status_code == 201 and added.json()["phrase"] == "air fryer" and added.json()["first_searched_on"] is None
        assert (await client.post("/market-discovery/categories", json={"phrase": "air  fryer"}, headers=headers(token_a))).status_code == 409
        assert (await client.post("/market-discovery/categories", json={"phrase": "!!"}, headers=headers(token_a))).status_code == 422
        assert (await client.post("/market-discovery/categories", json={"phrase": "saree"}, headers=headers(viewer))).status_code == 403

        listed = (await client.get("/market-discovery/categories", headers=headers(token_a))).json()
        assert [c["phrase"] for c in listed["categories"]] == ["air fryer"] and listed["limit"] == market_discovery.MAX_CATEGORIES
        assert (await client.get("/market-discovery/categories", headers=headers(viewer))).status_code == 200
        assert (await client.get("/market-discovery/categories", headers=headers(token_b))).json()["categories"] == []

        category = added.json()["id"]
        assert (await client.delete(f"/market-discovery/categories/{category}", headers=headers(token_b))).status_code == 404  # RLS
        assert (await client.delete(f"/market-discovery/categories/{category}", headers=headers(viewer))).status_code == 403
        assert (await client.delete(f"/market-discovery/categories/{category}", headers=headers(token_a))).status_code == 204
        assert (await client.get("/market-discovery/categories", headers=headers(token_a))).json()["categories"] == []
    stored = await admin_conn.fetchval("SELECT count(*) FROM products WHERE organization_id = $1", a)
    assert stored == 0


async def test_a_category_is_a_hidden_idea_and_catalogue_or_industry_phrases_are_not_added_twice(admin_conn, make_org):
    org = await make_org()
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes) VALUES "
                             "($1, 'Dog Bed', 'manual', 'active', '{\"search_query\": [\"dog bed\"]}'), "
                             "($1, 'Protein powder', 'industry_watch', 'watchlist', '{\"search_query\": [\"protein powder\"]}')", org)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        for taken in ("Dog bed", "protein powder"):
            with pytest.raises(market_discovery.DuplicateCategory):
                await market_discovery.add_category(db, org, taken)
        await market_discovery.add_category(db, org, "air fryer")
        await db.commit()
    row = await admin_conn.fetchrow("SELECT source, status, attributes, description_embedding IS NOT NULL AS embedded FROM products "
                                    "WHERE organization_id = $1 AND name = 'air fryer'", org)
    assert (row["source"], row["status"], json.loads(row["attributes"]), row["embedded"]) == (
        "market_discovery", "watchlist", {"search_query": ["air fryer"]}, True)


async def test_the_limit_is_refused_with_a_reason(admin_conn, make_org, monkeypatch):
    org = await make_org()
    monkeypatch.setattr(market_discovery, "MAX_CATEGORIES", 2)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await market_discovery.add_category(db, org, "air fryer")
        await market_discovery.add_category(db, org, "rice cooker")
        with pytest.raises(market_discovery.CategoryLimit, match="remove one"):
            await market_discovery.add_category(db, org, "toaster")


async def test_industry_idea_sync_never_removes_a_chosen_category(admin_conn, make_org):
    from app.market_watchlist import sync_watchlist

    org = await make_org()
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await market_discovery.add_category(db, org, "air fryer")
        await sync_watchlist(db, org, [])  # no industries: every industry idea goes
        await db.commit()
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE organization_id = $1 AND name = 'air fryer'", org) == 1


async def test_collectors_search_chosen_categories_before_industry_ideas(admin_conn, make_org, monkeypatch):
    org = await make_org()
    monkeypatch.setattr(settings, "client_seed_keywords_per_org", 2)  # room for the own product and one idea
    await admin_conn.execute("INSERT INTO products (organization_id, name, source, status, attributes) VALUES "
                             "($1, 'Dog Bed', 'manual', 'active', '{\"search_query\": [\"dog bed zzd\"]}'), "
                             "($1, 'Protein powder', 'industry_watch', 'watchlist', '{\"search_query\": [\"protein powder zzd\"]}')", org)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await market_discovery.add_category(db, org, "air fryer zzd")  # added last, searched before the older industry idea
        await db.commit()
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    try:
        await publish_client_seed_keywords()
        published = {r["keyword"] for r in await admin_conn.fetch("SELECT keyword FROM collector_seed_keywords")}
        assert {"dog bed zzd", "air fryer zzd"} <= published and "protein powder zzd" not in published
    finally:
        await admin_conn.execute("DELETE FROM collector_seed_keywords")


@pytest.mark.parametrize("country", ["US", "IN"])
async def test_listings_found_for_a_category_show_in_the_upside_list_in_both_markets(admin_conn, make_org, monkeypatch, country):
    monkeypatch.setattr(settings, "market", country)
    org, tag = await make_org(), uuid.uuid4().hex[:6]
    phrase, asin = f"air fryer {tag}", f"D{tag.upper()}000"[:10]
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        await market_discovery.add_category(db, org, phrase)
        await db.commit()
    await add_listing(admin_conn, phrase, asin, 0, 800, 50)
    try:
        items = {i.asin: i for i in (await read(org)).items}
        assert items[asin].phrase == phrase  # found under the chosen category, with no industry chosen at all
        async with fresh_worker_session() as db:
            await set_tenant(db, org)
            [(product, first)] = await market_discovery.list_categories(db)
        assert first is not None  # its search has been read
    finally:
        await admin_conn.execute("DELETE FROM amazon_listing_snapshots WHERE phrase = $1", phrase)


async def test_removing_a_category_never_removes_a_catalogue_product_or_an_industry_idea(admin_conn, make_org, asgi_app):
    org = await make_org()
    _, token = await user_token(admin_conn, org, "client_admin")
    ids = [r["id"] for r in await admin_conn.fetch(
        "INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Dog Bed', 'manual', 'active'), "
        "($1, 'Protein powder', 'industry_watch', 'watchlist') RETURNING id", org)]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        for product_id in ids:
            assert (await client.delete(f"/market-discovery/categories/{product_id}", headers=headers(token))).status_code == 404
    assert await admin_conn.fetchval("SELECT count(*) FROM products WHERE organization_id = $1", org) == 2
