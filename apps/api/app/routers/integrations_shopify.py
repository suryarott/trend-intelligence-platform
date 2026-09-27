"""Per-client Shopify connection (migration 0040), driven from the web
app's Sales Data screen.

Flow:
1. POST /integrations/shopify/install {shop} -> {authorize_url}. The web
   app sends the browser there; the merchant approves our app on Shopify.
2. Shopify redirects the browser to the WEB app's
   /integrations/shopify/callback page (SHOPIFY_APP_REDIRECT_URL), which
   posts the query string here with the user's own session.
3. POST /integrations/shopify/callback verifies Shopify's HMAC, the signed
   state (same org, same user, same shop), exchanges the code for an
   expiring offline token pair, stores it encrypted, and queues the first
   sync.

Completing the callback through the logged-in web session (rather than a
bare API redirect) is what stops someone from attaching their store to
another organization.

The three /webhooks/* endpoints are Shopify's mandatory privacy webhooks
plus app/uninstalled; they authenticate by HMAC, not by user session.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.connectors import shopify_app
from app.crypto import EncryptionNotConfiguredError, encrypt
from app.db import AsyncAdminSessionLocal, fresh_worker_session, get_db, set_tenant
from app.models import SalesHistory, ShopifyConnection

router = APIRouter(prefix="/integrations/shopify", tags=["integrations"])


class ShopifyStatusResponse(BaseModel):
    available: bool  # is the Shopify app configured on this deployment
    connected: bool
    shop_domain: str | None = None
    status: str | None = None
    last_synced_at: datetime | None = None
    last_error: str | None = None
    connected_at: datetime | None = None


class InstallRequest(BaseModel):
    shop: str


class InstallResponse(BaseModel):
    authorize_url: str


class CallbackRequest(BaseModel):
    # The redirect's full query string, as Shopify sent it — every param
    # is part of the HMAC, so none can be dropped or renamed.
    params: dict[str, str]


def _available() -> bool:
    try:
        shopify_app.require_configured()
        return True
    except shopify_app.ShopifyAppNotConfiguredError:
        return False


@router.get("", response_model=ShopifyStatusResponse)
async def get_status(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ShopifyStatusResponse:
    conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == current_user.organization_id))
    if conn is None or conn.status == "revoked":
        return ShopifyStatusResponse(available=_available(), connected=False)
    return ShopifyStatusResponse(
        available=_available(),
        connected=True,
        shop_domain=conn.shop_domain,
        status=conn.status,
        last_synced_at=conn.last_synced_at,
        last_error=conn.last_error,
        connected_at=conn.created_at,
    )


@router.post("/install", response_model=InstallResponse)
async def start_install(
    payload: InstallRequest,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
) -> InstallResponse:
    try:
        shopify_app.require_configured()
        shop = shopify_app.normalize_shop_domain(payload.shop)
    except shopify_app.ShopifyAppNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    state = shopify_app.make_state(current_user.organization_id, current_user.user_id, shop)
    return InstallResponse(authorize_url=shopify_app.authorize_url(shop, state))


@router.post("/callback", response_model=ShopifyStatusResponse)
async def complete_install(
    payload: CallbackRequest,
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> ShopifyStatusResponse:
    params = payload.params
    try:
        shopify_app.require_configured()
    except shopify_app.ShopifyAppNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if not shopify_app.verify_callback_hmac(params):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Shopify signature check failed.")
    try:
        shop = shopify_app.normalize_shop_domain(params.get("shop", ""))
        claims = shopify_app.read_state(params.get("state", ""))
    except (ValueError, shopify_app.ShopifyAuthError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if (
        claims["org"] != str(current_user.organization_id)
        or claims["user"] != str(current_user.user_id)
        or claims["shop"] != shop
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This Shopify install was started by a different user, organization or store.",
        )
    if not params.get("code"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Shopify didn't return an authorization code.")

    # A store can belong to only one organization (unique shop_domain).
    async with AsyncAdminSessionLocal() as admin_db:
        owner = await admin_db.scalar(select(ShopifyConnection.organization_id).where(ShopifyConnection.shop_domain == shop))
    if owner is not None and owner != current_user.organization_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That store is already connected to another account.")

    try:
        tokens = await shopify_app.exchange_code(shop, params["code"])
        access_encrypted = encrypt(tokens.access_token)
        refresh_encrypted = encrypt(tokens.refresh_token) if tokens.refresh_token else None
    except EncryptionNotConfiguredError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except shopify_app.ShopifyAuthError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == current_user.organization_id))
    if conn is None:
        conn = ShopifyConnection(organization_id=current_user.organization_id, shop_domain=shop, access_token_encrypted="")
        db.add(conn)
    conn.shop_domain = shop
    conn.access_token_encrypted = access_encrypted
    conn.access_token_expires_at = tokens.access_token_expires_at
    conn.refresh_token_encrypted = refresh_encrypted
    conn.refresh_token_expires_at = tokens.refresh_token_expires_at
    conn.scopes = tokens.scopes
    conn.status, conn.last_error = "active", None
    conn.connected_by = current_user.user_id
    await db.commit()

    from app.tasks.shopify_sync import sync_shopify_org_task

    sync_shopify_org_task.delay(str(current_user.organization_id))
    return ShopifyStatusResponse(
        available=True, connected=True, shop_domain=shop, status="active", connected_at=conn.created_at
    )


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED)
async def sync_now(
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> dict:
    conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == current_user.organization_id))
    if conn is None or conn.status == "revoked":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Shopify store connected.")
    from app.tasks.shopify_sync import sync_shopify_org_task

    sync_shopify_org_task.delay(str(current_user.organization_id))
    return {"queued": True}


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def disconnect(
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """Forgets the store and its tokens. Sales already imported stay —
    they're this org's history. (To stop Shopify-side access entirely the
    merchant also uninstalls the app in their Shopify admin.)"""
    await db.execute(delete(ShopifyConnection).where(ShopifyConnection.organization_id == current_user.organization_id))
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- webhooks (HMAC-authenticated, no user session) --------------------------


async def _verified_body(request: Request) -> dict:
    raw = await request.body()
    if not shopify_app.verify_webhook_hmac(raw, request.headers.get("X-Shopify-Hmac-Sha256")):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid webhook signature")
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


async def _org_for_shop(shop: str | None) -> uuid.UUID | None:
    if not shop:
        return None
    # Cross-tenant lookup (a webhook names a shop, not an org): app_admin, SELECT-only.
    async with AsyncAdminSessionLocal() as admin_db:
        return await admin_db.scalar(select(ShopifyConnection.organization_id).where(ShopifyConnection.shop_domain == shop))


@router.post("/webhooks/app-uninstalled")
async def webhook_app_uninstalled(request: Request) -> dict:
    """The merchant removed our app: tokens are dead, stop syncing."""
    body = await _verified_body(request)
    shop = request.headers.get("X-Shopify-Shop-Domain") or body.get("myshopify_domain")
    org_id = await _org_for_shop(shop)
    if org_id is not None:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            conn = await db.scalar(select(ShopifyConnection).where(ShopifyConnection.organization_id == org_id))
            if conn is not None:
                conn.status, conn.last_error = "revoked", "App uninstalled in Shopify admin"
                await db.commit()
    return {"ok": True}


@router.post("/webhooks/customers-data-request")
async def webhook_customers_data_request(request: Request) -> dict:
    """Mandatory privacy webhook. We store no customer data — orders are
    reduced to SKU, date, quantity and amounts — so there's nothing to
    return."""
    await _verified_body(request)
    return {"ok": True, "customer_data_stored": False}


@router.post("/webhooks/customers-redact")
async def webhook_customers_redact(request: Request) -> dict:
    """Mandatory privacy webhook. No customer data stored; nothing to erase."""
    await _verified_body(request)
    return {"ok": True, "customer_data_stored": False}


@router.post("/webhooks/shop-redact")
async def webhook_shop_redact(request: Request) -> dict:
    """Mandatory privacy webhook, sent 48h after uninstall: erase the store's
    data — its connection and every sales row imported from Shopify."""
    body = await _verified_body(request)
    shop = body.get("shop_domain") or request.headers.get("X-Shopify-Shop-Domain")
    org_id = await _org_for_shop(shop)
    if org_id is not None:
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            await db.execute(
                delete(SalesHistory).where(SalesHistory.organization_id == org_id, SalesHistory.source == "shopify")
            )
            await db.execute(delete(ShopifyConnection).where(ShopifyConnection.organization_id == org_id))
            await db.commit()
    return {"ok": True}
