"""Per-client Shopify (migration 0040): OAuth safety checks, token
handling and order import, against a mocked Shopify — no store needed."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.fernet import Fernet

from app.config import settings
from app.connectors import shopify_app
from app.crypto import decrypt, encrypt
from app.tasks import shopify_sync

SECRET = "test-client-secret"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setattr(settings, "shopify_app_client_id", "test-client-id")
    monkeypatch.setattr(settings, "shopify_app_client_secret", SECRET)
    monkeypatch.setattr(settings, "shopify_app_redirect_url", "https://app.example.org/integrations/shopify/callback")
    monkeypatch.setattr(settings, "integration_encryption_key", Fernet.generate_key().decode())


def _sign(params: dict) -> dict:
    message = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    return {**params, "hmac": hmac.new(SECRET.encode(), message.encode(), hashlib.sha256).hexdigest()}


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("my-store", "my-store.myshopify.com"),
        ("My-Store.myshopify.com", "my-store.myshopify.com"),
        ("https://my-store.myshopify.com/admin/orders", "my-store.myshopify.com"),
    ],
)
def test_shop_domain_normalized(raw, expected):
    assert shopify_app.normalize_shop_domain(raw) == expected


@pytest.mark.parametrize("raw", ["evil.com", "my-store.myshopify.com.evil.com", "", "a b.myshopify.com", "x@evil.com"])
def test_non_shopify_domains_rejected(raw):
    with pytest.raises(ValueError):
        shopify_app.normalize_shop_domain(raw)


def test_callback_hmac():
    params = _sign({"code": "abc", "shop": "my-store.myshopify.com", "state": "s", "timestamp": "1"})
    assert shopify_app.verify_callback_hmac(params)
    assert not shopify_app.verify_callback_hmac({**params, "shop": "other.myshopify.com"})
    assert not shopify_app.verify_callback_hmac({k: v for k, v in params.items() if k != "hmac"})


def test_webhook_hmac():
    body = b'{"shop_domain":"my-store.myshopify.com"}'
    good = base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()
    assert shopify_app.verify_webhook_hmac(body, good)
    assert not shopify_app.verify_webhook_hmac(body + b" ", good)
    assert not shopify_app.verify_webhook_hmac(body, None)


def test_state_binds_org_user_shop_and_expires(monkeypatch):
    org, user = uuid.uuid4(), uuid.uuid4()
    claims = shopify_app.read_state(shopify_app.make_state(org, user, "my-store.myshopify.com"))
    assert (claims["org"], claims["user"], claims["shop"]) == (str(org), str(user), "my-store.myshopify.com")
    monkeypatch.setattr(shopify_app, "STATE_TTL_SECONDS", -1)
    with pytest.raises(shopify_app.ShopifyAuthError):
        shopify_app.read_state(shopify_app.make_state(org, user, "my-store.myshopify.com"))


def test_authorize_url_requests_offline_scopes():
    url = shopify_app.authorize_url("my-store.myshopify.com", "STATE")
    assert url.startswith("https://my-store.myshopify.com/admin/oauth/authorize?")
    assert "client_id=test-client-id" in url and "scope=read_orders%2Cread_products%2Cread_inventory" in url and "state=STATE" in url
    assert "grant_options" not in url  # per-user (online) tokens would expire with the user's session


def test_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "shopify_app_client_secret", "")
    with pytest.raises(shopify_app.ShopifyAppNotConfiguredError):
        shopify_app.authorize_url("my-store.myshopify.com", "s")


def _order(order_id, created, lines, test=False, cancelled=None):
    return {
        "id": f"gid://shopify/Order/{order_id}",
        "createdAt": created,
        "cancelledAt": cancelled,
        "test": test,
        "lineItems": {"edges": [
            {"node": {"id": f"gid://shopify/LineItem/{order_id}{i}", "sku": sku, "quantity": qty,
                      "originalUnitPriceSet": {"shopMoney": {"amount": "20.00"}},
                      "totalDiscountSet": {"shopMoney": {"amount": "5.00"}}}}
            for i, (sku, qty) in enumerate(lines)
        ]},
    }


def test_order_rows_skip_test_cancelled_and_skuless():
    rows = shopify_app.order_to_sales_rows(_order(1, "2026-09-20T10:00:00Z", [("SKU-1", 2), ("", 1)]))
    assert rows == [{"external_id": "shopify-line-1-10", "date": datetime(2026, 9, 20).date(), "sku": "SKU-1",
                     "units_sold": 2, "revenue": 35.0, "discount": 5.0, "sales_channel": "shopify"}]
    assert shopify_app.order_to_sales_rows(_order(2, "2026-09-20T10:00:00Z", [("SKU-1", 1)], test=True)) == []
    assert shopify_app.order_to_sales_rows(
        _order(3, "2026-09-20T10:00:00Z", [("SKU-1", 1)], cancelled="2026-09-21T00:00:00Z")) == []


class FakeShopify:
    """Token endpoint + paginated GraphQL orders, with one THROTTLED reply."""

    def __init__(self):
        self.token_requests = []
        self.graphql_tokens = []
        self.throttled_once = False
        self.queries = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == "/admin/oauth/access_token":
            self.token_requests.append(body)
            return httpx.Response(200, json={"access_token": "new-access", "expires_in": 3600,
                                             "refresh_token": "new-refresh", "refresh_token_expires_in": 7776000,
                                             "scope": "read_orders,read_products"})
        assert request.url.path.endswith("/graphql.json")
        self.graphql_tokens.append(request.headers["X-Shopify-Access-Token"])
        if not self.throttled_once:
            self.throttled_once = True
            return httpx.Response(200, json={"errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}]})
        self.queries.append(body["variables"])
        if body["variables"]["after"] is None:
            return httpx.Response(200, json={"data": {"orders": {
                "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                "edges": [{"node": _order(100, "2026-09-10T12:00:00Z", [("TEST-SKU-A", 3)])}]}}})
        return httpx.Response(200, json={"data": {"orders": {
            "pageInfo": {"hasNextPage": False, "endCursor": None},
            "edges": [{"node": _order(101, "2026-09-11T12:00:00Z", [("TEST-SKU-A", 1), ("TEST-SKU-UNKNOWN", 4)])}]}}})


async def test_exchange_code_requests_expiring_token():
    fake = FakeShopify()
    async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
        tokens = await shopify_app.exchange_code("my-store.myshopify.com", "the-code", client)
    assert fake.token_requests[0]["expiring"] == "1" and fake.token_requests[0]["code"] == "the-code"
    assert tokens.refresh_token == "new-refresh" and tokens.access_token_expires_at > datetime.now(timezone.utc)


async def test_sync_refreshes_token_imports_orders_and_links_skus(admin_conn, make_org, monkeypatch):
    monkeypatch.setattr(shopify_app.asyncio, "sleep", _no_sleep)
    org_id = await make_org()
    product_id = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, sku, source) VALUES ($1, 'A', 'TEST-SKU-A', 'manual') RETURNING id",
        org_id)
    shop = f"t{uuid.uuid4().hex[:10]}.myshopify.com"
    await admin_conn.execute(
        "INSERT INTO shopify_connections (organization_id, shop_domain, access_token_encrypted, access_token_expires_at, "
        "refresh_token_encrypted, refresh_token_expires_at) VALUES ($1, $2, $3, $4, $5, $6)",
        org_id, shop, encrypt("old-access"), datetime.now(timezone.utc) - timedelta(minutes=1),
        encrypt("old-refresh"), datetime.now(timezone.utc) + timedelta(days=30))
    try:
        fake = FakeShopify()
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            result = await shopify_sync.sync_connection(org_id, client)

        assert result["inserted"] == 3 and result["unmatched_sku_count"] == 1, result
        # Expired access token was refreshed first, and the new one was used.
        assert fake.token_requests[0]["grant_type"] == "refresh_token"
        assert fake.token_requests[0]["refresh_token"] == "old-refresh"
        assert set(fake.graphql_tokens) == {"new-access"}
        row = await admin_conn.fetchrow("SELECT * FROM shopify_connections WHERE organization_id = $1", org_id)
        assert decrypt(row["access_token_encrypted"]) == "new-access"
        assert decrypt(row["refresh_token_encrypted"]) == "new-refresh"
        assert "new-access" not in row["access_token_encrypted"]  # encrypted at rest
        assert row["status"] == "active" and row["last_synced_at"] is not None and row["last_error"] is None
        sales = await admin_conn.fetch(
            "SELECT sku, product_id, units_sold FROM sales_history WHERE organization_id = $1 ORDER BY sku, units_sold", org_id)
        assert [(s["sku"], s["product_id"], s["units_sold"]) for s in sales] == [
            ("TEST-SKU-A", product_id, 1), ("TEST-SKU-A", product_id, 3), ("TEST-SKU-UNKNOWN", None, 4)]

        # Second run: incremental from the last Shopify sale, nothing duplicated.
        fake2 = FakeShopify()
        fake2.throttled_once = True
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake2)) as client:
            again = await shopify_sync.sync_connection(org_id, client)
        assert again["inserted"] == 0 and fake2.queries[0]["query"] == "created_at:>=2026-09-11"
        assert fake2.token_requests == []  # fresh token, no refresh
    finally:
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)


async def test_sync_failure_is_recorded_not_raised(admin_conn, make_org):
    org_id = await make_org()
    await admin_conn.execute(
        "INSERT INTO shopify_connections (organization_id, shop_domain, access_token_encrypted) VALUES ($1, $2, $3)",
        org_id, f"t{uuid.uuid4().hex[:10]}.myshopify.com", encrypt("tok"))
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401))) as client:
            result = await shopify_sync.sync_connection(org_id, client)
        assert "401" in result["error"]
        row = await admin_conn.fetchrow("SELECT status, last_error FROM shopify_connections WHERE organization_id = $1", org_id)
        assert row["status"] == "error" and "uninstalled" in row["last_error"]
    finally:
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)


async def _no_sleep(_seconds):
    return None


# --- stock levels (read_inventory) -----------------------------------------------------------------------------


def _variant(sku, qty, tracked=True):
    return {"sku": sku, "inventoryQuantity": qty, "inventoryItem": {"tracked": tracked}}


def test_stock_is_summed_per_sku_and_untracked_or_skuless_variants_say_nothing():
    assert shopify_app.stock_by_sku([
        _variant("A", 5), _variant("A", 3),  # two variants (sizes) sold under one SKU
        _variant("B", 0),  # tracked and sold out: a real zero
        _variant("C", 40, tracked=False),  # Shopify does not count it: not a zero
        _variant("", 9), _variant(None, 9),
        _variant("D", -2),  # oversold: kept as reported here, made 0 when stored
        {"sku": "E", "inventoryQuantity": None, "inventoryItem": {"tracked": True}},
    ]) == {"A": 8, "B": 0, "D": -2}


class FakeStockShopify:
    """Paginated GraphQL productVariants; `denied` answers like a store that never granted read_inventory."""

    def __init__(self, pages, denied=False):
        self.pages, self.denied, self.calls = pages, denied, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path.endswith("/graphql.json") and "productVariants" in body["query"]
        self.calls.append(body["variables"]["after"])
        if self.denied:
            return httpx.Response(200, json={"errors": [{"message": "Access denied for inventoryItem field.", "extensions": {"code": "ACCESS_DENIED"}}]})
        index = 0 if body["variables"]["after"] is None else int(body["variables"]["after"])
        last = index == len(self.pages) - 1
        return httpx.Response(200, json={"data": {"productVariants": {
            "pageInfo": {"hasNextPage": not last, "endCursor": None if last else str(index + 1)}, "nodes": self.pages[index]}}})


async def _stock_org(admin_conn, make_org):
    org_id = await make_org()
    pids = {}
    for sku, status in (("STK-A", "active"), ("STK-B", "active"), ("STK-IDEA", "watchlist")):
        pids[sku] = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, $2, $2, 'manual', $3) RETURNING id", org_id, sku, status)
    await admin_conn.execute(  # A already has an inventory row with a typed count; B has none yet
        "INSERT INTO product_inventory (product_id, organization_id, current_stock, lead_time_days, stock_as_of, stock_source) VALUES ($1, $2, 999, 21, $3, 'csv')",
        pids["STK-A"], org_id, datetime.now(timezone.utc) - timedelta(days=40))
    await admin_conn.execute(
        "INSERT INTO shopify_connections (organization_id, shop_domain, access_token_encrypted) VALUES ($1, $2, $3)",
        org_id, f"t{uuid.uuid4().hex[:10]}.myshopify.com", encrypt("tok"))
    return org_id, pids


async def test_the_stock_sync_records_each_skus_count_from_the_store(admin_conn, make_org):
    org_id, pids = await _stock_org(admin_conn, make_org)
    try:
        fake = FakeStockShopify([[_variant("STK-A", 12), _variant("STK-A", 3)], [_variant("STK-B", -1), _variant("STK-IDEA", 50), _variant("NOT-OURS", 7)]])
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            result = await shopify_sync.sync_inventory(org_id, client)
        assert fake.calls == [None, "1"]  # both pages read
        assert (result["recorded"], result["unmatched_sku_count"]) == (2, 2), result  # a market idea is not the client's stock
        rows = {r["product_id"]: r for r in await admin_conn.fetch(
            "SELECT product_id, current_stock, stock_source, stock_as_of, lead_time_days FROM product_inventory WHERE organization_id = $1", org_id)}
        a, b = rows[pids["STK-A"]], rows[pids["STK-B"]]
        assert (a["current_stock"], a["stock_source"], a["lead_time_days"]) == (15, "shopify", 21)  # the typed 999 is replaced; lead time kept
        assert (b["current_stock"], b["stock_source"]) == (0, "shopify")  # created; oversold counts as none on hand
        assert all(datetime.now(timezone.utc) - r["stock_as_of"] < timedelta(minutes=1) for r in (a, b))
        assert pids["STK-IDEA"] not in rows
        snaps = await admin_conn.fetch("SELECT product_id, on_hand, source FROM inventory_snapshots WHERE organization_id = $1", org_id)
        assert sorted((s["on_hand"], s["source"]) for s in snaps) == [(-1, "shopify"), (15, "shopify")]  # kept as reported
    finally:
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)


async def test_a_store_without_stock_access_is_asked_to_reconnect_and_its_orders_keep_syncing(admin_conn, make_org, monkeypatch):
    monkeypatch.setattr(shopify_app.asyncio, "sleep", _no_sleep)
    org_id, pids = await _stock_org(admin_conn, make_org)
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(FakeStockShopify([], denied=True))) as client:
            result = await shopify_sync.sync_inventory(org_id, client)
        assert result["error"] == shopify_sync.INVENTORY_SCOPE_MISSING
        row = await admin_conn.fetchrow("SELECT status, last_error FROM shopify_connections WHERE organization_id = $1", org_id)
        assert (row["status"], row["last_error"]) == ("active", shopify_sync.INVENTORY_SCOPE_MISSING)
        assert await admin_conn.fetchval("SELECT current_stock FROM product_inventory WHERE product_id = $1", pids["STK-A"]) == 999  # untouched

        fake = FakeShopify()  # the orders sync still works, and does not hide the note
        fake.throttled_once = True
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            assert "error" not in await shopify_sync.sync_connection(org_id, client)
        assert await admin_conn.fetchval("SELECT last_error FROM shopify_connections WHERE organization_id = $1", org_id) == shopify_sync.INVENTORY_SCOPE_MISSING

        async with httpx.AsyncClient(transport=httpx.MockTransport(FakeStockShopify([[_variant("STK-A", 4)]]))) as client:  # reconnected
            assert (await shopify_sync.sync_inventory(org_id, client))["recorded"] == 1
        assert await admin_conn.fetchval("SELECT last_error FROM shopify_connections WHERE organization_id = $1", org_id) is None
    finally:
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)


async def test_a_failed_stock_sync_is_recorded_not_raised(admin_conn, make_org):
    org_id, _ = await _stock_org(admin_conn, make_org)
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(401))) as client:
            result = await shopify_sync.sync_inventory(org_id, client)
        assert "uninstalled" in result["error"]
        row = await admin_conn.fetchrow("SELECT status, last_error FROM shopify_connections WHERE organization_id = $1", org_id)
        assert row["status"] == "error" and row["last_error"].startswith("Stock levels:")
    finally:
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)


async def test_an_organization_with_no_store_is_skipped(make_org):
    assert await shopify_sync.sync_inventory(await make_org()) == {"no_connection": True}


def _webhook_headers(body: bytes, shop: str) -> dict:
    signature = base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()
    return {"X-Shopify-Hmac-Sha256": signature, "X-Shopify-Shop-Domain": shop, "Content-Type": "application/json"}


async def _connected_store(admin_conn, org_id) -> str:
    shop = f"t{uuid.uuid4().hex[:10]}.myshopify.com"
    await admin_conn.execute(
        "INSERT INTO shopify_connections (organization_id, shop_domain, access_token_encrypted) VALUES ($1, $2, $3)",
        org_id, shop, encrypt("tok"))
    return shop


@pytest.mark.parametrize("path", ["app-uninstalled", "customers-data-request", "customers-redact", "shop-redact"])
async def test_a_webhook_without_a_valid_signature_is_refused(asgi_app, path):
    body = b'{"shop_domain":"my-store.myshopify.com"}'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        unsigned = await client.post(f"/integrations/shopify/webhooks/{path}", content=body)
        forged = await client.post(f"/integrations/shopify/webhooks/{path}", content=body,
                                   headers={**_webhook_headers(body, "my-store.myshopify.com"), "X-Shopify-Hmac-Sha256": "AAAA"})
    assert unsigned.status_code == 401 and forged.status_code == 401


@pytest.mark.parametrize("path", ["customers-data-request", "customers-redact"])
async def test_the_customer_privacy_webhooks_say_no_customer_data_is_stored(asgi_app, path):
    body = b'{"shop_domain":"my-store.myshopify.com","customer":{"id":1}}'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        reply = await client.post(f"/integrations/shopify/webhooks/{path}", content=body, headers=_webhook_headers(body, "my-store.myshopify.com"))
    assert reply.status_code == 200 and reply.json() == {"ok": True, "customer_data_stored": False}


async def test_an_uninstall_marks_the_connection_revoked(admin_conn, make_org, asgi_app):
    org_id = await make_org()
    shop = await _connected_store(admin_conn, org_id)
    body = json.dumps({"myshopify_domain": shop}).encode()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            reply = await client.post("/integrations/shopify/webhooks/app-uninstalled", content=body, headers=_webhook_headers(body, shop))
        assert reply.status_code == 200
        row = await admin_conn.fetchrow("SELECT status, last_error FROM shopify_connections WHERE organization_id = $1", org_id)
        assert row["status"] == "revoked" and "uninstalled" in row["last_error"]
    finally:
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)


async def test_a_shop_redact_erases_the_connection_and_only_the_shopify_sales(admin_conn, make_org, asgi_app):
    org_id = await make_org()
    shop = await _connected_store(admin_conn, org_id)
    for source in ("shopify", "csv_upload"):
        await admin_conn.execute(
            "INSERT INTO sales_history (organization_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, 'S', '2026-11-01', 2, $2, $3)",
            org_id, source, f"{source}-1")
    body = json.dumps({"shop_domain": shop}).encode()
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            reply = await client.post("/integrations/shopify/webhooks/shop-redact", content=body, headers=_webhook_headers(body, shop))
        assert reply.status_code == 200
        assert await admin_conn.fetchval("SELECT count(*) FROM shopify_connections WHERE organization_id = $1", org_id) == 0
        left = await admin_conn.fetch("SELECT source FROM sales_history WHERE organization_id = $1", org_id)
        assert [r["source"] for r in left] == ["csv_upload"]
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM shopify_connections WHERE organization_id = $1", org_id)
