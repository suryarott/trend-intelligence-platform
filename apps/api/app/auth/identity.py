"""Resolves "who is this" from a bearer token — the identity layer.

Two paths:
  - verify_clerk_token()      real Clerk session tokens, verified against
                               Clerk's own published JWKS. This is the
                               production path (§25.2/§25.6).
  - issue_dev_identity_token()/verify_dev_identity_token()
                               a local-only stand-in for Clerk's hosted
                               sign-in UI, so the rest of the auth scaffold
                               (provisioning, org/role resolution, RLS
                               scoping) is testable without a live Clerk
                               application. Hard-gated to environment=="local"
                               in every function that issues or accepts one —
                               never reachable in any other environment.

Identity here answers "who" only. "What org, what role" is resolved
separately from our own `users` table (app/routers/auth.py) — we do not
rely on Clerk's own Organizations feature, so tenancy stays fully owned by
our RLS model (BR-009) regardless of which identity provider authenticated
the request.
"""

import time
import uuid
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, status

from app.config import settings

DEV_TOKEN_ISSUER = "local-dev"


@dataclass
class VerifiedIdentity:
    external_auth_id: str
    email: str | None
    provider: str  # "clerk" | "local-dev"


_jwks_client: "jwt.PyJWKClient | None" = None


def _get_jwks_client() -> "jwt.PyJWKClient":
    global _jwks_client
    if _jwks_client is None:
        if not settings.clerk_issuer:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=(
                    "Clerk is not configured (CLERK_ISSUER unset) — this deployment "
                    "cannot verify real Clerk tokens yet. Set CLERK_ISSUER to your "
                    "Clerk Frontend API URL once an application exists."
                ),
            )
        jwks_url = f"{settings.clerk_issuer.rstrip('/')}/.well-known/jwks.json"
        _jwks_client = jwt.PyJWKClient(jwks_url, cache_keys=True)
    return _jwks_client


def verify_clerk_token(token: str) -> VerifiedIdentity:
    """Verify a real Clerk session token via Clerk's published JWKS.

    NOT YET EXERCISED END-TO-END — there's no live Clerk application
    configured (CLERK_ISSUER is empty), so this path is unreachable in
    local testing today; it raises 503 rather than silently accepting
    anything until real keys are set. Wire CLERK_ISSUER (and
    CLERK_SECRET_KEY, for future Backend API calls) when a Clerk app exists,
    then this becomes the only path used outside environment=="local".
    """
    client = _get_jwks_client()
    try:
        signing_key = client.get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=settings.clerk_issuer,
            options={"require": ["exp", "iss", "sub"]},
        )
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid Clerk token: {exc}") from exc

    return VerifiedIdentity(external_auth_id=claims["sub"], email=claims.get("email"), provider="clerk")


def issue_dev_identity_token(email: str) -> str:
    """Local-only stand-in for Clerk's hosted sign-in. Never valid, never
    callable, outside environment == "local" — see app/routers/auth.py's
    /auth/dev-login, which also gates on this before calling it.
    """
    if settings.environment != "local":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    # Deterministic per email so repeated dev-logins resolve to the same
    # external_auth_id, the way a real IdP would give the same user back.
    external_id = f"dev_{uuid.uuid5(uuid.NAMESPACE_DNS, email)}"
    now = int(time.time())
    return jwt.encode(
        {"sub": external_id, "email": email, "iss": DEV_TOKEN_ISSUER, "iat": now, "exp": now + 3600},
        settings.app_jwt_secret,
        algorithm="HS256",
    )


def verify_dev_identity_token(token: str) -> VerifiedIdentity:
    if settings.environment != "local":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
    claims = jwt.decode(
        token,
        settings.app_jwt_secret,
        algorithms=["HS256"],
        issuer=DEV_TOKEN_ISSUER,
        options={"require": ["exp", "iss", "sub"]},
    )
    return VerifiedIdentity(external_auth_id=claims["sub"], email=claims.get("email"), provider="local-dev")


def verify_identity_token(token: str) -> VerifiedIdentity:
    """Accepts a real Clerk token everywhere, or — local environment only —
    a dev token. Every non-local environment goes straight to Clerk; the
    dev-token issuer path is unreachable there (see the 404 gates above),
    so there's no risk of a dev token being accepted in production.
    """
    if settings.environment == "local":
        try:
            return verify_dev_identity_token(token)
        except jwt.InvalidTokenError:
            pass  # not a dev token (e.g. wrong signature/issuer) — fall through to Clerk
    return verify_clerk_token(token)
