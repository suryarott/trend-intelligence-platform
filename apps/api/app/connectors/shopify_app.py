"""Per-client Shopify: our own Shopify app, installed by each client on
their store through OAuth (authorization code grant), then used to pull
orders into sales_history and, daily, stock levels per SKU into
product_inventory (scope read_inventory; app/stock.py). Complements app/connectors/shopify.py, which
remains the single-store, env-configured path for the original pilot.

Current Shopify rules this follows (checked 2026-09-27):
- Custom apps can no longer be created in a merchant's admin (since
  2026-01-01), and client-credentials tokens only work when the app and
  store belong to the same Shopify organization — so a multi-client
  platform needs its own app and the authorization code grant.
- Apps created after 2026-04-01 must use *expiring* offline tokens:
  request with `expiring=1`; the access token lasts 1 hour and comes with
  a 90-day refresh token. Every refresh returns a new pair.
- New apps should use the GraphQL Admin API (REST is legacy), so orders
  are read with the GraphQL `orders` query.
- Without the `read_all_orders` scope (which Shopify must approve), apps
  see only the last 60 days of orders — less than the 8 weeks forecasting
  needs, so older history may still have to come by CSV.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
import jwt

from app.config import settings
from app.raw_archive import archive

SHOP_DOMAIN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}\.myshopify\.com$")
STATE_TTL_SECONDS = 600
PAGE_SIZE = 100
MAX_THROTTLE_RETRIES = 5
# Refresh this long before expiry so a sync never starts with a token
# that dies mid-pagination.
REFRESH_MARGIN = timedelta(minutes=5)


class ShopifyAppNotConfiguredError(RuntimeError):
    pass


class ShopifyAuthError(RuntimeError):
    pass


class ShopifyScopeError(RuntimeError):
    """The store's grant lacks a scope the request needs (a store connected before read_inventory was asked for)."""


def require_configured() -> None:
    if not (settings.shopify_app_client_id and settings.shopify_app_client_secret and settings.shopify_app_redirect_url):
        raise ShopifyAppNotConfiguredError(
            "Shopify connection isn't set up on this deployment (SHOPIFY_APP_CLIENT_ID / "
            "SHOPIFY_APP_CLIENT_SECRET / SHOPIFY_APP_REDIRECT_URL)."
        )


def normalize_shop_domain(value: str) -> str:
    """Accepts 'my-store', 'my-store.myshopify.com' or a pasted admin URL;
    returns 'my-store.myshopify.com' or raises ValueError. The strict
    pattern matters: the domain is interpolated into URLs we call with
    our client secret, so it must never point anywhere but Shopify."""
    shop = (value or "").strip().lower()
    shop = re.sub(r"^https?://", "", shop).split("/")[0]
    if shop and "." not in shop:
        shop = f"{shop}.myshopify.com"
    if not SHOP_DOMAIN_RE.match(shop):
        raise ValueError("Enter your store's myshopify.com address, e.g. my-store.myshopify.com")
    return shop


# --- OAuth ----------------------------------------------------------------


def make_state(organization_id, user_id, shop: str) -> str:
    """Signed, short-lived state binding the install to the org, the user
    who started it and the shop. The callback is completed by the same
    logged-in user (the web app posts it with their session), and must
    match all three — so nobody can graft their store onto another org."""
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "purpose": "shopify_install",
            "org": str(organization_id),
            "user": str(user_id),
            "shop": shop,
            "nonce": secrets.token_urlsafe(16),
            "iat": now,
            "exp": now + timedelta(seconds=STATE_TTL_SECONDS),
        },
        settings.app_jwt_secret,
        algorithm="HS256",
    )


def read_state(state: str) -> dict:
    try:
        claims = jwt.decode(state, settings.app_jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise ShopifyAuthError(f"Install link expired or invalid ({exc}). Start the connection again.") from exc
    if claims.get("purpose") != "shopify_install":
        raise ShopifyAuthError("Invalid install state.")
    return claims


def authorize_url(shop: str, state: str) -> str:
    require_configured()
    query = urlencode(
        {
            "client_id": settings.shopify_app_client_id,
            "scope": settings.shopify_app_scopes,
            "redirect_uri": settings.shopify_app_redirect_url,
            "state": state,
        }
    )
    return f"https://{shop}/admin/oauth/authorize?{query}"


def verify_callback_hmac(params: dict[str, str]) -> bool:
    """Shopify signs the redirect's query string: hex HMAC-SHA256, keyed
    with our client secret, over the other params sorted and joined as
    k=v&k=v."""
    received = params.get("hmac", "")
    message = "&".join(f"{k}={v}" for k, v in sorted(params.items()) if k not in ("hmac", "signature"))
    expected = hmac.new(settings.shopify_app_client_secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return bool(received) and hmac.compare_digest(expected, received)


def verify_webhook_hmac(raw_body: bytes, header_value: str | None) -> bool:
    """Webhooks: base64 HMAC-SHA256 of the raw body, keyed with our client secret."""
    if not header_value or not settings.shopify_app_client_secret:
        return False
    digest = hmac.new(settings.shopify_app_client_secret.encode(), raw_body, hashlib.sha256).digest()
    return hmac.compare_digest(base64.b64encode(digest).decode(), header_value)


@dataclass
class Tokens:
    access_token: str
    access_token_expires_at: datetime | None
    refresh_token: str | None
    refresh_token_expires_at: datetime | None
    scopes: str | None


def _tokens_from(body: dict) -> Tokens:
    if not body.get("access_token"):
        raise ShopifyAuthError(f"Shopify returned no access token: {body.get('error_description') or body}")
    now = datetime.now(timezone.utc)
    expires_in = body.get("expires_in")
    refresh_in = body.get("refresh_token_expires_in")
    return Tokens(
        access_token=body["access_token"],
        access_token_expires_at=now + timedelta(seconds=int(expires_in)) if expires_in else None,
        refresh_token=body.get("refresh_token"),
        refresh_token_expires_at=now + timedelta(seconds=int(refresh_in)) if refresh_in else None,
        scopes=body.get("scope"),
    )


async def _token_request(shop: str, data: dict, client: httpx.AsyncClient | None = None) -> Tokens:
    require_configured()
    payload = {"client_id": settings.shopify_app_client_id, "client_secret": settings.shopify_app_client_secret, **data}
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=30.0)
    try:
        response = await client.post(f"https://{shop}/admin/oauth/access_token", json=payload)
    finally:
        if owns_client:
            await client.aclose()
    if response.status_code >= 400:
        raise ShopifyAuthError(f"Shopify token request failed ({response.status_code}): {response.text[:300]}")
    return _tokens_from(response.json())


async def exchange_code(shop: str, code: str, client: httpx.AsyncClient | None = None) -> Tokens:
    return await _token_request(shop, {"code": code, "expiring": "1"}, client)


async def refresh(shop: str, refresh_token: str, client: httpx.AsyncClient | None = None) -> Tokens:
    return await _token_request(shop, {"grant_type": "refresh_token", "refresh_token": refresh_token}, client)


def needs_refresh(expires_at: datetime | None) -> bool:
    return expires_at is not None and expires_at - REFRESH_MARGIN <= datetime.now(timezone.utc)


# --- orders (GraphQL Admin API) ---------------------------------------------

ORDERS_QUERY = """
query Orders($first: Int!, $after: String, $query: String) {
  orders(first: $first, after: $after, query: $query, sortKey: CREATED_AT) {
    pageInfo { hasNextPage endCursor }
    edges {
      node {
        id
        createdAt
        cancelledAt
        test
        lineItems(first: 100) {
          edges {
            node {
              id
              sku
              quantity
              originalUnitPriceSet { shopMoney { amount } }
              totalDiscountSet { shopMoney { amount } }
            }
          }
        }
      }
    }
  }
}
"""


def order_to_sales_rows(order: dict) -> list[dict]:
    """One sales_history row per line item with a SKU — the same shape and
    external_id scheme as app/connectors/shopify.py's REST path, so the
    two can never double-insert the same line item. Test and cancelled
    orders aren't real demand and are skipped."""
    if order.get("test") or order.get("cancelledAt") or not order.get("createdAt"):
        return []
    order_id = str(order["id"]).rsplit("/", 1)[-1]  # gid://shopify/Order/123 -> 123
    sale_date = datetime.fromisoformat(order["createdAt"].replace("Z", "+00:00")).astimezone(timezone.utc).date()
    rows = []
    for edge in (order.get("lineItems") or {}).get("edges") or []:
        item = edge.get("node") or {}
        sku = (item.get("sku") or "").strip()
        if not sku:
            continue
        quantity = int(item.get("quantity") or 0)
        price = float(((item.get("originalUnitPriceSet") or {}).get("shopMoney") or {}).get("amount") or 0)
        discount = float(((item.get("totalDiscountSet") or {}).get("shopMoney") or {}).get("amount") or 0)
        line_id = str(item.get("id", "")).rsplit("/", 1)[-1]
        rows.append(
            {
                "external_id": f"shopify-line-{order_id}-{line_id}",
                "date": sale_date,
                "sku": sku,
                "units_sold": quantity,
                "revenue": round(price * quantity - discount, 2),
                "discount": discount,
                "sales_channel": "shopify",
            }
        )
    return rows


async def _graphql_pages(shop: str, access_token: str, query: str, variables: dict, connection: str, archive_name: str, client):
    """Yields each page of a paginated GraphQL connection (`data[connection]`), retrying THROTTLED pages, archiving each."""
    url = f"https://{shop}/admin/api/{settings.shopify_api_version}/graphql.json"
    headers = {"X-Shopify-Access-Token": access_token, "Content-Type": "application/json"}
    throttle_retries = 0
    while True:
        response = await client.post(url, headers=headers, json={"query": query, "variables": variables})
        if response.status_code == 401:
            raise ShopifyAuthError("Shopify rejected the access token (401) — the app may have been uninstalled.")
        response.raise_for_status()
        body = response.json()
        if body.get("errors"):
            codes = {(e.get("extensions") or {}).get("code") for e in body["errors"]}
            if "THROTTLED" in codes and throttle_retries < MAX_THROTTLE_RETRIES:
                # Shopify's cost-based limit refills continuously; wait and retry this page.
                throttle_retries += 1
                await asyncio.sleep(2 * throttle_retries)
                continue
            if "ACCESS_DENIED" in codes:
                raise ShopifyScopeError(f"Shopify refused the request for lack of a permission: {str(body['errors'])[:300]}")
            raise RuntimeError(f"Shopify GraphQL error: {str(body['errors'])[:300]}")
        throttle_retries = 0
        await archive("api", archive_name, body, shop=shop)
        page = body["data"][connection]
        yield page
        if not page["pageInfo"]["hasNextPage"]:
            return
        variables = {**variables, "after": page["pageInfo"]["endCursor"]}


# --- stock levels (GraphQL Admin API, scope read_inventory) -------------------------------------------------

INVENTORY_QUERY = """
query Variants($first: Int!, $after: String) {
  productVariants(first: $first, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      sku
      inventoryQuantity
      inventoryItem { tracked }
    }
  }
}
"""


def stock_by_sku(variants: list[dict]) -> dict[str, int]:
    """{SKU: units on hand across all locations} from productVariants nodes. Variants whose stock Shopify does not track
    say nothing about stock (their quantity is meaningless) and are left out, as are variants with no SKU; variants that
    share a SKU are added up."""
    out: dict[str, int] = {}
    for v in variants:
        sku = (v.get("sku") or "").strip()
        if not sku or not (v.get("inventoryItem") or {}).get("tracked") or v.get("inventoryQuantity") is None:
            continue
        out[sku] = out.get(sku, 0) + int(v["inventoryQuantity"])
    return out


async def fetch_stock(shop: str, access_token: str, client: httpx.AsyncClient | None = None) -> dict[str, int]:
    """Units on hand per SKU, summed over the store's locations (`inventoryQuantity`). The query asks only for SKU and
    quantities, so each page is archived as is."""
    variants: list[dict] = []
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=60.0)
    try:
        async for page in _graphql_pages(
            shop, access_token, INVENTORY_QUERY, {"first": PAGE_SIZE, "after": None}, "productVariants", "shopify_inventory", client,
        ):
            variants.extend(page["nodes"])
    finally:
        if owns_client:
            await client.aclose()
    return stock_by_sku(variants)


async def fetch_orders(
    shop: str, access_token: str, created_at_min: str | None = None, client: httpx.AsyncClient | None = None
) -> list[dict]:
    variables: dict = {"first": PAGE_SIZE, "after": None, "query": f"created_at:>={created_at_min}" if created_at_min else None}
    rows: list[dict] = []
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=60.0)
    try:
        # The query asks only for order id, dates, SKU, quantity and prices (no customer details), so each page is
        # archived as is.
        async for orders in _graphql_pages(shop, access_token, ORDERS_QUERY, variables, "orders", "shopify_orders", client):
            for edge in orders["edges"]:
                rows.extend(order_to_sales_rows(edge["node"]))
    finally:
        if owns_client:
            await client.aclose()
    return rows
