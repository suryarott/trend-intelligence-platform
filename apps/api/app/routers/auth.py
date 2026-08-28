"""§28 Auth group — signup/login, adapted for token-based identity instead
of email+password (Clerk owns credentials; see app/auth/identity.py).

Flow: verify identity (Clerk, or locally the dev stand-in) -> resolve/create
the matching `users` row -> issue our own app-session token carrying
org_id + role (app/auth/session.py). That app token is what every other
endpoint (see app/auth/dependencies.py) expects as the bearer token.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.auth.identity import VerifiedIdentity, issue_dev_identity_token, verify_identity_token
from app.auth.session import issue_app_token
from app.config import settings
from app.db import get_db, set_current_identity, set_tenant
from app.models import BusinessProfile, Organization, Role, User

router = APIRouter(prefix="/auth", tags=["auth"])
bearer_scheme = HTTPBearer()


# --- local-only stand-in for Clerk's hosted sign-in ------------------------


class DevLoginRequest(BaseModel):
    email: EmailStr


class DevLoginResponse(BaseModel):
    identity_token: str


@router.post(
    "/dev-login",
    response_model=DevLoginResponse,
    include_in_schema=(settings.environment == "local"),
)
def dev_login(payload: DevLoginRequest) -> DevLoginResponse:
    """Stands in for Clerk's hosted sign-in UI so the rest of this scaffold
    is testable without a live Clerk application. 404s outside
    environment == "local" — see app/auth/identity.py::issue_dev_identity_token.
    """
    return DevLoginResponse(identity_token=issue_dev_identity_token(payload.email))


# --- real signup / login ----------------------------------------------------


class SignupRequest(BaseModel):
    organization_name: str


class SessionResponse(BaseModel):
    access_token: str
    organization_id: uuid.UUID
    role: str


async def _resolve_identity(credentials: HTTPAuthorizationCredentials) -> VerifiedIdentity:
    return verify_identity_token(credentials.credentials)


@router.post("/signup", response_model=SessionResponse)
async def signup(
    payload: SignupRequest,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    identity = await _resolve_identity(credentials)

    # Self-lookup only — see set_current_identity()'s docstring and
    # migrations/versions/0002_users_self_lookup.py for why this is safe
    # under RLS even though we don't know the org yet.
    await set_current_identity(db, identity.external_auth_id)
    existing = await db.scalar(select(User).where(User.external_auth_id == identity.external_auth_id))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Account already exists — use /auth/login")

    role = await db.scalar(select(Role).where(Role.name == "client_admin"))
    if role is None:
        raise HTTPException(status_code=500, detail="client_admin role not seeded — check migrations")

    org = Organization(name=payload.organization_name, status="active")
    db.add(org)
    await db.flush()  # assigns org.id, visible to the rest of this transaction

    # Now that org.id exists, scope this transaction to it — the users/
    # business_profiles inserts below are RLS-checked on write (BR-009).
    await set_tenant(db, org.id)

    db.add(BusinessProfile(organization_id=org.id))
    user = User(
        organization_id=org.id,
        email=identity.email or f"{identity.external_auth_id}@unknown.local",
        external_auth_id=identity.external_auth_id,
        role_id=role.id,
    )
    db.add(user)
    await db.flush()
    await db.commit()

    token = issue_app_token(user.id, org.id, role.name)
    return SessionResponse(access_token=token, organization_id=org.id, role=role.name)


@router.post("/login", response_model=SessionResponse)
async def login(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    identity = await _resolve_identity(credentials)

    await set_current_identity(db, identity.external_auth_id)
    result = await db.execute(
        select(User, Role.name).join(Role, User.role_id == Role.id).where(
            User.external_auth_id == identity.external_auth_id
        )
    )
    row = result.first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No account for this identity — use /auth/signup"
        )
    user, role_name = row

    token = issue_app_token(user.id, user.organization_id, role_name)
    return SessionResponse(access_token=token, organization_id=user.organization_id, role=role_name)


# --- protected route, proves the whole chain works end to end --------------


class MeResponse(BaseModel):
    user_id: uuid.UUID
    organization_id: uuid.UUID
    role: str


@router.get("/me", response_model=MeResponse)
async def me(current_user: CurrentUser = Depends(get_current_user)) -> MeResponse:
    return MeResponse(
        user_id=current_user.user_id,
        organization_id=current_user.organization_id,
        role=current_user.role,
    )
