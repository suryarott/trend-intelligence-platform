"""FastAPI dependency that turns a bearer app-session token into a
request-scoped CurrentUser, and puts the DB session into that user's org
context for RLS (BR-009) before any route handler touches it.
"""

import uuid

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session import decode_app_token
from app.db import get_db, set_tenant

bearer_scheme = HTTPBearer(auto_error=False)


class CurrentUser:
    def __init__(self, user_id: uuid.UUID, organization_id: uuid.UUID, role: str):
        self.user_id = user_id
        self.organization_id = organization_id
        self.role = role


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> CurrentUser:
    if credentials is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    try:
        claims = decode_app_token(credentials.credentials)
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid or expired session token: {exc}"
        ) from exc

    user = CurrentUser(
        user_id=uuid.UUID(claims["sub"]),
        organization_id=uuid.UUID(claims["org_id"]),
        role=claims["role"],
    )
    await set_tenant(db, user.organization_id)
    return user


def require_role(*allowed_roles: str):
    """§34 Roles and Permissions — a route-level gate, not the full matrix.

    Sprint 9 applies this only to the new /admin/* routes (all
    super_admin/platform_admin-only, matching §34's "Manage all
    organizations"/"Manage scoring rules"/"Manage data sources"/"View
    admin monitoring"/"Review/merge trends (global)" rows, which are ✅ for
    exactly those two roles and ❌ for every client role). Retrofitting
    §34's finer client_admin/client_manager/viewer distinctions onto every
    Sprint 1-8 endpoint is deliberately NOT done here — that's a much
    larger, orthogonal change the sprint plan itself defers to Sprint 10's
    "full sweep of every §40 acceptance-criteria row", not this sprint's
    Reports/Admin App scope.
    """

    async def _check(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if current_user.role not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role for this endpoint")
        return current_user

    return _check
