"""Competitor stores read through Firecrawl, client side (app/competitor_stores.py; Firecrawl phase 2): matching a product to store products,
the events two store reads make, stock lookups answered from an approved store's page instead of DataForSEO, the pricing card and the
Product Detail rows."""

import json
import uuid
from datetime import date, timedelta

import httpx
import pytest

from app import competitor_stores as cs
from app.auth.session import issue_app_token
from app.tasks import price_events as events_task
from app.tasks import stock_checks as stock_task

TODAY = date.today()


# --- the rules (pure) --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seller, domain", [
    ("Allbirds", "allbirds.com"), ("ALLBIRDS ", "allbirds.com"), ("Gymshark", "gymshark.com"), ("Fellow", "fellowproducts.com"),
    ("Amazon.com", None), ("Al", None), (None, None), ("Brooklinen Inc", None),
])
def test_a_seller_is_an_approved_store_by_its_domain_name_or_the_name_a_client_gave_it(seller, domain):
    stores = {"allbirds.com": None, "shop.gymshark.com": None, "fellowproducts.com": "Fellow", "brooklinen.com": None}
    expected = "shop.gymshark.com" if domain == "gymshark.com" else domain
    assert cs.seller_store(seller, stores) == expected


def match(**over):
    base = {"domain": "zzshop.com", "product_key": "shopify:1", "url": "https://zzshop.com/products/x", "title": "Wool Runner", "price": 80.0,
            "currency": "USD", "availability": "in_stock", "captured_on": TODAY, "previous_price": 100.0, "previous_availability": "in_stock",
            "previous_on": TODAY - timedelta(days=7), "maybe_new": False, "match": 1.0}
    return {**base, **over}


def test_a_price_cut_of_ten_percent_or_more_is_an_event_with_its_source_and_a_smaller_one_is_not():
    (event,) = cs.store_events(match())
    assert event["kind"] == "competitor_price_drop" and event["headline"] == "zzshop.com cut “Wool Runner” by 20%, from $100.00 to $80.00."
    assert event["details"]["source"] == "firecrawl" and event["details"]["drop_pct"] == 20.0
    assert cs.store_events(match(price=95.0)) == []
    assert cs.store_events(match(price=120.0)) == []  # a rise is not an event


def test_a_store_price_without_a_currency_is_shown_in_the_markets_currency(monkeypatch):
    from app.pricing_markets import MARKETS

    monkeypatch.setattr(cs, "HOME", MARKETS["IN"])
    (event,) = cs.store_events(match(currency=None))  # a Shopify store's product list carries no currency
    assert event["headline"] == "zzshop.com cut “Wool Runner” by 20%, from ₹100.00 to ₹80.00."


def test_stock_changes_and_a_new_product_are_events_and_one_read_alone_says_nothing_changed():
    kinds = lambda **o: [e["kind"] for e in cs.store_events(match(price=100.0, **o))]  # noqa: E731
    assert kinds(availability="out_of_stock") == ["competitor_out_of_stock"]
    assert kinds(previous_availability="out_of_stock") == ["competitor_back_in_stock"]
    assert kinds(previous_availability="unknown", availability="out_of_stock") == []  # unknown before: not a stockout
    assert kinds(previous_price=None, previous_availability=None, previous_on=None) == []
    assert kinds(previous_price=None, previous_availability=None, previous_on=None, maybe_new=True) == ["new_competitor_product"]
    old = TODAY - timedelta(days=10)
    assert kinds(previous_price=None, previous_availability=None, previous_on=None, maybe_new=True, captured_on=old) == []


def test_a_listing_title_loses_its_sellers_name_and_storefront_words_before_matching_the_sellers_store():
    assert cs.listing_title("Weekend Wash Throw Blanket Brooklinen Official Store", "Brooklinen", "brooklinen.com") == "Weekend Wash Throw Blanket"
    assert cs.listing_title("IKEA HOLMVI throw", "IKEA", "ikea.com") == "HOLMVI throw"
    assert cs.listing_title(None, "X", "x.com") == ""


def test_a_store_reading_has_one_stable_event_reading_id():
    assert cs.reading_id(match()) == cs.reading_id(match(price=1.0)) != cs.reading_id(match(captured_on=TODAY - timedelta(days=1)))


# --- with the database ---------------------------------------------------------------------------------------------------------


async def snapshot(admin_conn, domain, key, title, price, availability, days_ago, currency="USD"):
    await admin_conn.execute(
        "INSERT INTO competitor_product_snapshots (captured_on, domain, product_key, url, title, price, currency, availability) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
        TODAY - timedelta(days=days_ago), domain, key, f"https://{domain}/products/{key}", title, price, currency, availability)


@pytest.fixture
async def stores(admin_conn):
    """Two approved stores (one whose catalogue reads are complete) and one rejected, each read twice a week apart."""
    tag = uuid.uuid4().hex[:6]
    shop, other, rejected = f"zzshop{tag}.com", f"zzother{tag}.com", f"zzgone{tag}.com"
    for domain, status, complete in ((shop, "approved", True), (other, "approved", False), (rejected, "rejected", False)):
        await admin_conn.execute("INSERT INTO collector_scrape_targets (domain, source, status, catalogue_complete) VALUES ($1, 'admin', $2, $3)",
                                 domain, status, complete)
    for days, price, stock in ((7, 100, "in_stock"), (0, 80, "in_stock")):
        await snapshot(admin_conn, shop, "shopify:1", "Wool Runner Mizzle Waterproof Sneaker", price, stock, days)
    for days, stock in ((7, "in_stock"), (0, "out_of_stock")):
        await snapshot(admin_conn, shop, "shopify:2", "Tree Dasher Running Shoe", 120, stock, days)
    await snapshot(admin_conn, shop, "shopify:3", "Wool Runner Mizzle Kids", 60, "in_stock", 0)  # new this week at a complete store
    await snapshot(admin_conn, other, "url:a", "Wool Runner Mizzle copy", 70, "in_stock", 0)
    await snapshot(admin_conn, rejected, "url:b", "Wool Runner Mizzle Waterproof Sneaker", 1, "in_stock", 0)
    yield type("S", (), {"shop": shop, "other": other, "rejected": rejected, "tag": tag})
    await admin_conn.execute("DELETE FROM competitor_product_snapshots WHERE domain = ANY($1)", [shop, other, rejected])
    await admin_conn.execute("DELETE FROM collector_scrape_targets WHERE domain = ANY($1)", [shop, other, rejected])
    await admin_conn.execute("DELETE FROM raw_signals WHERE source = 'firecrawl_store' AND query = ANY($1)", [shop, other])


async def test_store_matches_rank_approved_stores_products_by_title_words_with_their_previous_read(stores, admin_db):
    found = await cs.store_matches(admin_db, "Wool Runner Mizzle Waterproof Sneaker", domains=[stores.shop, stores.other], limit=5)
    assert [(m["domain"], m["product_key"]) for m in found][:1] == [(stores.shop, "shopify:1")]
    best = found[0]
    assert (float(best["price"]), float(best["previous_price"]), best["previous_on"], best["match"]) == (80.0, 100.0, TODAY - timedelta(days=7), 1.0)
    assert all(m["match"] >= 0.6 for m in found)  # "Tree Dasher" shares nothing; the floor drops weak matches
    assert stores.rejected not in {m["domain"] for m in await cs.store_matches(admin_db, "Wool Runner Mizzle Waterproof Sneaker")}


async def follow(admin_conn, org, name, keyword):
    pid = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status, price, attributes) VALUES ($1, $2, 'manual', 'active', 90, $3::jsonb) RETURNING id",
        org, name, json.dumps({"search_query": [keyword]}))
    await admin_conn.execute(
        "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')",
        pid, org, keyword)
    return pid


async def test_the_daily_price_events_include_store_changes_once_each(stores, admin_conn, make_org, monkeypatch):
    async def no_delivery(db, rule, message):
        return "sent", ""
    monkeypatch.setattr(events_task, "_attempt_channel_delivery", no_delivery)
    monkeypatch.setattr(cs, "approved_stores", _only(stores.shop))
    org = await make_org()
    await follow(admin_conn, org, "Wool Runner Mizzle Waterproof Sneaker", f"wool runner {stores.tag}")
    try:
        made, _ = await events_task._evaluate_org(org)  # no Google Shopping reading at all: the store events stand alone
        rows = await admin_conn.fetch("SELECT kind, headline, details FROM price_events WHERE organization_id = $1 ORDER BY kind", org)
        assert [r["kind"] for r in rows] == ["competitor_price_drop", "new_competitor_product"] and made == 2
        assert rows[0]["headline"] == f"{stores.shop} cut “Wool Runner Mizzle Waterproof Sneaker” by 20%, from $100.00 to $80.00."
        assert json.loads(rows[0]["details"])["source"] == "firecrawl"
        assert (await events_task._evaluate_org(org))[0] == 0  # the same reads: not again
    finally:
        await admin_conn.execute("DELETE FROM price_events WHERE organization_id = $1", org)


def _only(domain):
    async def stores(db):
        return {domain: None}
    return stores


class NoMerchant:
    """A DataForSEO client that fails the test if a lookup is paid for."""
    posted: list = []

    async def product_info(self, listing_id, location_code=None, language_code=None):
        self.posted.append(listing_id)
        raise AssertionError("a paid lookup for a listing an approved store sells")


async def test_a_listing_sold_by_an_approved_store_is_looked_up_on_its_page_with_no_dataforseo_call(stores, admin_conn, make_org, monkeypatch):
    org = await make_org()
    keyword = f"wool runner {stores.tag}"
    await follow(admin_conn, org, "Wool Runner Mizzle", keyword)
    seller = stores.shop.split(".")[0]
    offers = [{"title": "Tree Dasher Running Shoe", "price": 118.0, "currency": "USD", "seller": seller, "listing_id": f"L{stores.tag}", "url": None}]
    offers += [{"title": f"Other shoe {i}", "price": 130.0 + i, "currency": "USD", "seller": f"S{i % 9}", "listing_id": None, "url": None} for i in range(20)]
    reading = await admin_conn.fetchval(
        "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, currency, offers, offers_count, captured_at) "
        "VALUES ($1, 2840, 'en', 'done', 'USD', $2::jsonb, 21, now()) RETURNING id", keyword, json.dumps(offers))
    try:
        api = NoMerchant()
        out = await stock_task.plan_stock_checks(api)
        assert out["from_stores"] == 1 and api.posted == []
        row = await admin_conn.fetchrow("SELECT status, source, url, cost_usd, sellers FROM competitor_stock_checks WHERE keyword = $1", keyword)
        assert (row["status"], row["source"], row["url"], float(row["cost_usd"])) == ("done", "firecrawl", f"https://{stores.shop}/products/shopify:2", 0.0)
        assert json.loads(row["sellers"]) == [{"name": seller, "availability": "out_of_stock", "price": 120.0, "currency": "USD"}]
    finally:
        await admin_conn.execute("DELETE FROM competitor_stock_checks WHERE keyword = $1", keyword)
        await admin_conn.execute("DELETE FROM merchant_search_prices WHERE id = $1", reading)


async def test_a_dearer_store_listing_gets_a_free_lookup_and_one_with_no_matching_page_is_skipped_not_paid(stores, admin_conn, make_org):
    org = await make_org()
    keyword = f"wool runner {stores.tag}"
    await follow(admin_conn, org, "Wool Runner Mizzle", keyword)
    seller = stores.shop.split(".")[0]
    offers = [{"title": f"Cheap shoe {i}", "price": 50.0 + i, "currency": "USD", "seller": f"S{i % 9}", "listing_id": f"C{i}{stores.tag}", "url": None} for i in range(20)]
    offers += [{"title": "Tree Dasher Running Shoe", "price": 140.0, "currency": "USD", "seller": seller, "listing_id": f"T{stores.tag}", "url": None},
               {"title": "Something the store never listed", "price": 150.0, "currency": "USD", "seller": seller, "listing_id": f"N{stores.tag}", "url": None}]
    reading = await admin_conn.fetchval(
        "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, currency, offers, offers_count, captured_at) "
        "VALUES ($1, 2840, 'en', 'done', 'USD', $2::jsonb, 22, now()) RETURNING id", keyword, json.dumps(offers))

    class Merchant:
        posted: list = []

        async def product_info(self, listing_id, location_code=None, language_code=None):
            from app.connectors.dataforseo_merchant import PostedTask
            self.posted.append(listing_id)
            return PostedTask(task_id=f"t-{listing_id}", cost_usd=0.002)
    try:
        api = Merchant()
        out = await stock_task.plan_stock_checks(api)
        assert out["from_stores"] == 1 and len(api.posted) == 3  # the 3 cheapest paid as before; the store's two listings are not
        assert f"N{stores.tag}" not in api.posted and f"T{stores.tag}" not in api.posted
        assert await admin_conn.fetchval("SELECT source FROM competitor_stock_checks WHERE listing_id = $1", f"T{stores.tag}") == "firecrawl"
    finally:
        await admin_conn.execute("DELETE FROM competitor_stock_checks WHERE keyword = $1", keyword)
        await admin_conn.execute("DELETE FROM merchant_search_prices WHERE id = $1", reading)


@pytest.fixture
async def web(asgi_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        yield client


async def client_of(admin_conn, org):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'viewer'), $2) RETURNING id",
        org, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return {"Authorization": f"Bearer {issue_app_token(uid, org, 'viewer')}"}


async def test_the_pricing_card_shows_this_week_at_the_clients_competitor_stores(stores, admin_conn, make_org, web):
    org = await make_org()
    await admin_conn.execute("INSERT INTO business_profiles (organization_id, competitors) VALUES ($1, $2) ON CONFLICT (organization_id) DO UPDATE SET competitors = $2",
                             org, [f"https://www.{stores.shop}/", "Some Brand"])
    await admin_conn.execute(
        "INSERT INTO raw_signals (source, external_id, raw_text, url, query, metrics) VALUES ('firecrawl_store', $1, $2, $3, $4, $5::jsonb)",
        f"{stores.shop}:shopify:3", f"New at {stores.shop}: Wool Runner Mizzle Kids, 60.00", f"https://{stores.shop}/products/shopify:3", stores.shop,
        json.dumps({"price": "60.00"}))
    try:
        body = (await web.get("/pricing/competitor-stores", headers=await client_of(admin_conn, org))).json()
        assert body["stores"] == [stores.shop]  # named by the client; the other store sells nothing it follows
        assert [(m["product_key"], m["change_pct"]) for m in body["price_moves"]] == [("shopify:1", -20.0)]
        assert [s["product_key"] for s in body["stockouts"]] == ["shopify:2"]
        assert body["new_products"] == [{"domain": stores.shop, "url": f"https://{stores.shop}/products/shopify:3", "title": "Wool Runner Mizzle Kids, 60.00",
                                         "price": "60.00", "seen_on": TODAY.isoformat()}]
    finally:
        await admin_conn.execute("DELETE FROM business_profiles WHERE organization_id = $1", org)


async def test_product_detail_lists_the_closest_store_products(stores, admin_conn, make_org, web, monkeypatch):
    monkeypatch.setattr(cs, "approved_stores", _only(stores.shop))
    org = await make_org()
    pid = await follow(admin_conn, org, "Wool Runner Mizzle Waterproof Sneaker", f"wool runner {stores.tag}")
    rows = (await web.get(f"/products/{pid}/store-matches", headers=await client_of(admin_conn, org))).json()
    assert rows[0]["domain"] == stores.shop and rows[0]["price"] == 80.0 and rows[0]["previous_price"] == 100.0 and rows[0]["match"] == 1.0
    other_org = await make_org()
    assert (await web.get(f"/products/{pid}/store-matches", headers=await client_of(admin_conn, other_org))).status_code == 404  # another client's product
