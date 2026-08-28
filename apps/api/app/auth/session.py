"""Our own app-session token — issued after an identity (Clerk or, locally,
the dev stand-in) is verified and resolved against the `users` table.

This is the token clients actually use for every authenticated API call —
it carries org_id + role directly (§25.6: "Auth/Authz: JWT with org+role
claims; role checks enforced per-endpoint"), so authorization doesn't need
a DB round trip on every request just to find out which org a caller
belongs to. Provider-independent by design: swapping Clerk in for the dev
identity path later doesn't touch this layer at all.
"""

import time
import uuid

import jwt

from app.config import settings


def issue_app_token(user_id: uuid.UUID, organization_id: uuid.UUID, role: str) -> str:
    now = int(time.time())
    return jwt.encode(
        {
            "sub": str(user_id),
            "org_id": str(organization_id),
            "role": role,
            "iat": now,
            "exp": now + settings.app_jwt_ttl_seconds,
        },
        settings.app_jwt_secret,
        algorithm="HS256",
    )


def decode_app_token(token: str) -> dict:
    return jwt.decode(
        token,
        settings.app_jwt_secret,
        algorithms=["HS256"],
        options={"require": ["exp", "sub", "org_id", "role"]},
    )
