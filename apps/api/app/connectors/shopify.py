"""Shopify catalog connector (§9) — feature-flagged off, not licensed yet.

[NEEDS VALIDATION] The Sprint 1-2 plan explicitly holds this connector
"pending the pre-sprint validation gate": a Shopify Partner account plus
Admin API access (an app installed on a real or dev store, with the
`read_products` scope at minimum) is required before this can call
anything real. That access has not been obtained as of this writing.

Tracked here rather than silently skipped: whoever picks this up next
needs (1) a Shopify Partner account, (2) a dev/test store or a design-
partner's real store with the connector app installed, (3) an Admin API
access token with `read_products` scope, wired into
`settings.shopify_access_token` / `settings.shopify_shop_domain`.

Until then, `settings.shopify_connector_enabled` stays False and every
method here fails loudly rather than faking success — same pattern as
Clerk (app/auth/identity.py) and Anthropic (app/llm.py) before their
credentials existed. Do not stub this out with fake/sample data; a
"catalog" silently populated from fixtures is worse than an explicit
501 from the API layer.
"""

from __future__ import annotations

from app.config import settings


class ShopifyConnector:
    """Pulls a store's product catalog for ingestion into `products`
    (app/models.py). Not wired to any router yet — see module docstring.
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

    async def fetch_products(self) -> list[dict]:
        raise NotImplementedError(
            "Shopify Admin API integration not yet implemented — blocked on the "
            "licensing/validation gate described in this module's docstring."
        )
