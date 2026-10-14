"""Publishing what the clients sell for the collectors to search: own products
first, then market ideas, one row per phrase, no organisation ids, stale rows gone."""

import json

from app.tasks.client_keywords import publish_client_seed_keywords


async def _product(admin_conn, org_id, name, status, query=None, source="manual"):
    await admin_conn.execute(
        "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, $2, $3, $4, $5::jsonb)",
        org_id, name, source, status, json.dumps({"search_query": [query]}) if query else None)


async def test_own_products_come_first_then_market_ideas_and_stale_phrases_are_removed(admin_conn, make_org):
    org_a, org_b = await make_org(), await make_org()
    await _product(admin_conn, org_a, "Cricket Bat", "active")  # no phrase: its name is used
    await _product(admin_conn, org_a, "Titanium Widget (3-pack)", "active", "titanium widget zz")
    await _product(admin_conn, org_a, "Pickleball paddles", "watchlist", "pickleball paddles zz", "industry_watch")
    await _product(admin_conn, org_b, "CRICKET  BAT", "active")  # the same phrase from another client: one row
    await _product(admin_conn, org_b, "Cricket Bat Idea", "watchlist", "cricket bat", "industry_watch")  # own product wins
    await _product(admin_conn, org_b, "Headlamp", "watchlist", "headlamp zz", "industry_watch")
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    await admin_conn.execute("INSERT INTO collector_seed_keywords (keyword, rank) VALUES ('stale phrase zz', 0)")
    try:
        result = await publish_client_seed_keywords()
        rows = await admin_conn.fetch("SELECT keyword, rank FROM collector_seed_keywords ORDER BY rank")
        order = [r["keyword"] for r in rows]
        assert [r["rank"] for r in rows] == list(range(len(rows)))  # a clean 0..n ranking
        assert order.count("cricket bat") == 1 and "stale phrase zz" not in order
        own, ideas = ["cricket bat", "titanium widget zz"], ["pickleball paddles zz", "headlamp zz"]
        assert set(own) | set(ideas) <= set(order)
        assert max(order.index(k) for k in own) < min(order.index(k) for k in ideas)  # own products first
        assert result["keywords_published"] == len(order) and result["own_products"] >= 2
        columns = {r["column_name"] for r in await admin_conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'collector_seed_keywords'")}
        assert columns == {"keyword", "rank", "updated_at"}  # no organisation id, no SKU: only the phrase

        await admin_conn.execute("DELETE FROM products WHERE organization_id = $1 AND name = 'Headlamp'", org_b)
        await publish_client_seed_keywords()  # a removed product's phrase leaves the pool
        assert "headlamp zz" not in [r["keyword"] for r in await admin_conn.fetch("SELECT keyword FROM collector_seed_keywords")]
    finally:
        await admin_conn.execute("DELETE FROM collector_seed_keywords")


async def test_every_client_gets_a_share_when_the_pool_is_smaller_than_the_catalogues(admin_conn, make_org, monkeypatch):
    from app.config import settings

    big, small = await make_org(), await make_org()
    for i in range(5):
        await _product(admin_conn, big, f"Big item {i}", "active", f"bigzz item {i}")
    await _product(admin_conn, small, "Only item", "active", "smallzz only item")
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    monkeypatch.setattr(settings, "client_seed_keywords_total", 2)
    try:
        await publish_client_seed_keywords()
        published = [r["keyword"] for r in await admin_conn.fetch("SELECT keyword FROM collector_seed_keywords")]
        assert set(published) == {"bigzz item 0", "smallzz only item"}  # one each, not five from the big one
    finally:
        await admin_conn.execute("DELETE FROM collector_seed_keywords")



async def test_the_industries_active_clients_chose_are_published_without_saying_who_chose_them(admin_conn, make_org):
    a, b, gone = await make_org(), await make_org(), await make_org()
    await admin_conn.execute("UPDATE organizations SET industries = $2 WHERE id = $1", a, ["Pet Supplies", "Home Goods & Furniture"])
    await admin_conn.execute("UPDATE organizations SET industries = $2 WHERE id = $1", b, ["Pet Supplies", "Musical instruments zz"])
    await admin_conn.execute("UPDATE organizations SET industries = $2, status = 'suspended' WHERE id = $1", gone, ["Toys & Games"])
    await admin_conn.execute("DELETE FROM collector_industries")
    await admin_conn.execute("INSERT INTO collector_industries (industry) VALUES ('Stale industry zz')")
    try:
        result = await publish_client_seed_keywords()
        published = {r["industry"] for r in await admin_conn.fetch("SELECT industry FROM collector_industries")}
        assert {"Pet Supplies", "Home Goods & Furniture", "Musical instruments zz"} <= published
        assert "Toys & Games" not in published and "Stale industry zz" not in published  # a suspended client's, and one nobody chose now
        assert result["industries_published"] == len(published)
        columns = {r["column_name"] for r in await admin_conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'collector_industries'")}
        assert columns == {"industry", "updated_at"}
    finally:
        await admin_conn.execute("DELETE FROM collector_industries")
        await admin_conn.execute("DELETE FROM collector_seed_keywords")
