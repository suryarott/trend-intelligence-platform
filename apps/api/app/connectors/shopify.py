"""Shopify connector (§9 catalog, Sprint 13 orders) — feature-flagged off,
not licensed yet.

[NEEDS VALIDATION] The Sprint 1-2 plan explicitly holds this connector
"pending the pre-sprint validation gate": a Shopify Partner account plus
Admin API access (an app installed on a real or dev store, with the
`read_products` scope at minimum) is required before this can call
anything real. That access has not been obtained as of this writing.
Sprint 13's fetch_orders() additionally needs the `read_orders` scope —
broader than the catalog-only scope §9/§11/§33 originally assumed;
[NEEDS VALIDATION] on Shopify's own partner/app-review terms for that
wider grant, same open item docs/FORECASTING_ENGINE_PLAN.md §6 already
flagged before any code here existed.

Tracked here rather than silently skipped: whoever picks this up next
needs (1) a Shopify Partner account, (2) a dev/test store or a design-
partner's real store with the connector app installed, (3) an Admin API
access token with `read_products`+`read_orders` scopes, wired into
`settings.shopify_access_token` / `settings.shopify_shop_domain`.

Until then, `settings.shopify_connector_enabled` stays False and every
method here fails loudly rather than faking success — same pattern as
Clerk (app/auth/identity.py) and Anthropic (app/llm.py) before their
credentials existed. Do not stub this out with fake/sample data; a
"catalog" (or a sales history) silently populated from fixtures is worse
than an explicit failure from the API layer.

One access token + shop domain per deployment (not a per-org OAuth flow)
— same "operator's own credentials" pattern as every real connector in
apps/ingestion-engine, extended here rather than replaced with a new
multi-tenant architecture the rest of this codebase doesn't otherwise
have: this platform's pilot model is concierge-assisted design-partner
brands (§41), not self-serve multi-tenant signup yet. `fetch_orders()`'s
data therefore belongs to exactly one org — `settings.shopify_organization_id`
— never inferred or guessed.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import httpx

from app.config import settings

API_VERSION = "2024-01"
PAGE_LIMIT = 250  # Shopify's own per-page ceiling for this endpoint


class ShopifyConnector:
    """Pulls one store's product catalog (fetch_products, §9 — still not
    implemented, out of Sprint 13's scope) or order history
    (fetch_orders, Sprint 13) for the single org configured via
    settings.shopify_organization_id. Not wired to any router — see
    module docstring on why this platform's pilot model doesn't need one.
    """

    def __init__(self) -> None:
        if not settings.shopify_connector_enabled:
            raise RuntimeError(
                "Shopify connector is disabled (shopify_connector_enabled=False). "
                "It is gated on a Shopify Partner account + Admin API access that "
                "hasn't been obtained yet — see app/connectors/shopify.py module "
                "docstring. This is a deliberate block, not a bug."
            )
        if not settings.shopify_access_token or not settings.shopify_shop_domain:
            raise RuntimeError(
                "shopify_connector_enabled=True but shopify_access_token / "
                "shopify_shop_domain are not set — cannot construct ShopifyConnector."
            )
        if not settings.shopify_organization_id:
            raise RuntimeError(
                "shopify_connector_enabled=True but shopify_organization_id is not set — "
                "fetch_orders() must know which organization this store's data belongs to."
            )

    async def fetch_products(self) -> list[dict]:
        raise NotImplementedError(
            "Shopify Admin API integration not yet implemented — blocked on the "
            "licensing/validation gate described in this module's docstring."
        )

    async def fetch_orders(self, created_at_min: str | None = None) -> list[dict]:
        """Returns sales_history-shaped dicts (date/sku/units_sold/revenue/
        discount/sales_channel/external_id), one per order line item, not
        one per order — sales_history's own grain (app/models.py's
        SalesHistory docstring). `created_at_min` is an ISO-8601 timestamp;
        the caller (app/tasks/shopify_sync.py) supplies its own incremental
        cursor, this method has no opinion on how far back to look.

        Paginated via Shopify's cursor-based `Link` header (REST Admin API
        since 2019-10 — a `page_info` token, not page numbers); a 429
        response's `Retry-After` header is honored once per page, since
        the leaky-bucket limit on this endpoint is real and not this
        connector's to work around with a bigger retry budget.
        """
        rows: list[dict] = []
        url = f"https://{settings.shopify_shop_domain}/admin/api/{API_VERSION}/orders.json"
        params: dict = {"status": "any", "limit": PAGE_LIMIT}
        if created_at_min:
            params["created_at_min"] = created_at_min

        headers = {"X-Shopify-Access-Token": settings.shopify_access_token}

        async with httpx.AsyncClient(headers=headers, timeout=30.0) as client:
            while url:
                response = await client.get(url, params=params)
                if response.status_code == 429:
                    retry_after = float(response.headers.get("Retry-After", "2"))
                    await asyncio.sleep(retry_after)
                    continue
                response.raise_for_status()
                body = response.json()

                for order in body.get("orders") or []:
                    rows.extend(_order_to_sales_rows(order))

                url, params = _next_page(response.headers.get("Link"))

        return rows


def _next_page(link_header: str | None) -> tuple[str | None, dict]:
    """Shopify's Link header: `<url>; rel="next", <url>; rel="previous"` —
    only `rel="next"` matters for forward pagination; its own query string
    already carries the next page_info token, so the params dict returned
    alongside it must be empty (a page_info request rejects any of the
    original filter params being repeated)."""
    if not link_header:
        return None, {}
    for part in link_header.split(","):
        segment = part.strip()
        if 'rel="next"' in segment:
            next_url = segment.split(";")[0].strip().strip("<>")
            return next_url, {}
    return None, {}


def _order_to_sales_rows(order: dict) -> list[dict]:
    order_id = order.get("id")
    created_at_raw = order.get("created_at")
    if order_id is None or not created_at_raw:
        return []
    # A real `date` object, not its ISO string — sales_history.sale_date is
    # a DATE column and asyncpg's driver needs the actual type here (a
    # string binds fine through the ORM's SalesHistory(sale_date=...) path,
    # app/tasks/sales.py's CSV parser included, but not through this dict's
    # eventual Core `insert().values()` in app/tasks/shopify_sync.py).
    sale_date = datetime.fromisoformat(created_at_raw).astimezone(timezone.utc).date()

    rows = []
    for line_item in order.get("line_items") or []:
        sku = (line_item.get("sku") or "").strip()
        if not sku:
            # No SKU on this line item at all (not even an unmatched one) —
            # nothing to key sales_history's own sku/product_id resolution
            # on (app/tasks/sales.py's exact matching logic), so this row
            # would be unattributable to anything. Skipped, not zero-filled.
            continue
        quantity = int(line_item.get("quantity") or 0)
        price = float(line_item.get("price") or 0)
        discount = float(line_item.get("total_discount") or 0)
        rows.append(
            {
                "external_id": f"shopify-line-{order_id}-{line_item.get('id')}",
                "date": sale_date,
                "sku": sku,
                "units_sold": quantity,
                "revenue": round(price * quantity - discount, 2),
                "discount": discount,
                "sales_channel": "shopify",
            }
        )
    return rows
