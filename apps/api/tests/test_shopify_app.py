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
    assert "client_id=test-client-id" in url and "scope=read_orders%2Cread_products" in url and "state=STATE" in url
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
