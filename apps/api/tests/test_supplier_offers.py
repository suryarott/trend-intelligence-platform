"""Supplier offers and social accounts (app/supplier_offers.py): a client sees only its own phrases' offers, from the newest read in its
market, with the facts the site gave; accounts show their newest followers, the change over a week and their newest posts."""

import json
import uuid

import httpx

from app.config import settings
from tests.test_market_discovery import headers
from tests.test_switches import user_token


async def add_offer(conn, phrase, days_ago, title, country="US", site="alibaba", facts=None, rank=1):
    await conn.execute(
        "INSERT INTO marketplace_listing_snapshots (marketplace, country, captured_on, page_type, query, rank, product_id, title, price, currency, url, source, seller, facts) "
        "VALUES ($1, $2, current_date - $3::int, 'search', $4, $5, $6, $7, 2.50, 'USD', 'https://www.alibaba.com/x', 'scraper', 'Mat Co', $8::jsonb)",
        site, country, days_ago, phrase, rank, uuid.uuid4().hex, title, json.dumps(facts) if facts else None)


async def test_a_client_sees_the_newest_offers_of_its_own_phrases_only(admin_conn, make_org, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "market", "US")
    a, b = await make_org(), await make_org()
    mine, other = f"zzsup mat {uuid.uuid4().hex[:6]}", f"zzsup lamp {uuid.uuid4().hex[:6]}"
    _, token = await user_token(admin_conn, a, "viewer")
    for org, phrase in ((a, mine.title()), (b, other)):
        await admin_conn.execute("INSERT INTO products (organization_id, name, status) VALUES ($1, $2, 'active')", org, phrase)
    await add_offer(admin_conn, mine, 9, "Old read")
    await add_offer(admin_conn, mine, 2, "Second", rank=2)
    await add_offer(admin_conn, mine, 2, "First", facts={"min_order": 100, "order_unit": "pieces", "sold_count": 1200, "supplier_years": 6,
                                                         "reorder_rate_pct": "n/a", "verified_supplier": True})
    await add_offer(admin_conn, mine, 1, "Other market", country="IN")
    await add_offer(admin_conn, mine, 1, "Not a supplier site", site="walmart")
    await add_offer(admin_conn, other, 1, "Another client's product")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.get("/supplier-offers")).status_code in (401, 403)
            body = (await client.get("/supplier-offers", headers=headers(token))).json()
        assert body["tracked"] == 1 and [p["phrase"] for p in body["phrases"]] == [mine]
        first, second = body["phrases"][0]["offers"]
        assert (first["title"], first["min_order"], first["order_unit"], first["sold_count"], first["verified_supplier"], first["supplier"]) == ("First", 100, "pieces", 1200, True, "Mat Co")
        assert first["reorder_rate_pct"] is None  # a value that is not a number is not shown
        assert (second["title"], second["min_order"]) == ("Second", None)  # read before the facts were kept
    finally:
        await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE query = ANY($1)", [mine, other])


async def test_accounts_show_the_newest_reading_the_weeks_change_and_newest_posts(admin_conn, make_org, asgi_app):
    _, token = await user_token(admin_conn, await make_org(), "viewer")
    tag = uuid.uuid4().hex[:8]
    big, new, stale = (f"youtube:@zz{n}{tag}" for n in ("big", "new", "stale"))
    for account, days, followers in ((big, 0, 1500), (big, 3, 1400), (big, 8, 1000), (new, 1, None), (stale, 40, 9)):
        await admin_conn.execute("INSERT INTO social_account_snapshots (captured_on, account, platform, handle, title, url, followers) "
                                 "VALUES (current_date - $1::int, $2, 'youtube', '@h', 'T', 'https://y.example', $3)", days, account, followers)
    for i in range(5):
        await admin_conn.execute("INSERT INTO social_post_snapshots (captured_on, post_id, account, title, url, views, posted_on) "
                                 "VALUES (current_date, $1, $2, $3, 'https://y.example/p', 10, current_date - $4::int)", f"zz{tag}{i}", big, f"post {i}", i)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.get("/social-accounts")).status_code in (401, 403)
            rows = {r["account"]: r for r in (await client.get("/social-accounts", headers=headers(token))).json() if tag in r["account"]}
        assert set(rows) == {big, new}
        assert (rows[big]["followers"], rows[big]["followers_gained"], [p["title"] for p in rows[big]["posts"]]) == (1500, 500, ["post 0", "post 1", "post 2"])
        assert (rows[new]["followers"], rows[new]["followers_gained"], rows[new]["posts"]) == (None, None, [])
    finally:
        await admin_conn.execute("DELETE FROM social_account_snapshots WHERE account = ANY($1)", [big, new, stale])
        await admin_conn.execute("DELETE FROM social_post_snapshots WHERE account = $1", big)
