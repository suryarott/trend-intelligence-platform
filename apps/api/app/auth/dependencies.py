"""FastAPI dependency that turns a bearer app-session token into a
request-scoped CurrentUser, and puts the DB session into that user's org
context for RLS (BR-009) before any route handler touches it.
"""

import uuid

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.session import decode_app_token
from app.db import get_db, set_tenant
from app.models import Organization
from app.org_status import SUSPENDED, SUSPENDED_DETAIL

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
    # ponytail: one primary-key read per request; add a short cache if it ever shows in profiles.
    if await db.scalar(select(Organization.status).where(Organization.id == user.organization_id)) == SUSPENDED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SUSPENDED_DETAIL)
    return user


def require_role(*allowed_roles: str):
    """§34 Roles and Permissions — a generic route-level gate.

    Sprint 9 applied this only to the new /admin/* routes (all
    super_admin/platform_admin-only). Sprint 10 retrofits §34's finer
    client_admin/client_manager/viewer distinctions onto the existing
    client-scope routers using this exact same dependency — see
    CLIENT_EDITOR_ROLES/CLIENT_ADMIN_ONLY below and each router's own
    call sites. Two rows of §34's matrix have no endpoint to gate at all
    yet and stay undone for that reason, not an oversight: "Invite/remove
    team members" (no Team Management screen/endpoint has ever been
    built — §26 screen 17) and "Submit feedback/outcomes" (no `feedback`
    table/endpoint — deferred since Sprint 9, see README's Sprint 9
    section on the `outcomes`/`feedback` tables' scope).
    """

    async def _check(current_user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if current_user.role not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role for this endpoint")
        return current_user

    return _check


# §34's matrix, the client-scope columns: client_admin can do everything
# below; client_manager can do everything except "Manage own org
# settings"; viewer can do neither (view-only endpoints need no gate at
# all — every authenticated org member passes them, matching §34's ✅ for
# all three roles on "View dashboard/trends/opportunities"/"Export
# reports"). CLIENT_ADMIN_ONLY is its own tuple (not "one role" inlined
# at each call site) so every org-settings call site reads the same way
# and stays in sync if this ever needs a super_admin override later.
CLIENT_EDITOR_ROLES = ("client_admin", "client_manager")
CLIENT_ADMIN_ONLY = ("client_admin",)
