"""§28 Auth group — signup/login, adapted for token-based identity instead
of email+password (Clerk owns credentials; see app/auth/identity.py).

Flow: verify identity (Clerk, or locally the dev stand-in) -> resolve/create
the matching `users` row -> issue our own app-session token carrying
org_id + role (app/auth/session.py). That app token is what every other
endpoint (see app/auth/dependencies.py) expects as the bearer token.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.auth.identity import VerifiedIdentity, issue_dev_identity_token, verify_identity_token
from app.auth.session import issue_app_token
from app.config import settings
from app.db import get_db, set_current_identity, set_tenant
from app.models import BusinessProfile, Organization, OrganizationInvite, Role, User
from app.org_status import ACTIVE_USER, REMOVED_DETAIL, SUSPENDED, SUSPENDED_DETAIL
from app.plans import PILOT_DAYS
from app.pricing_markets import HOME
from app.rate_limit import limiter
from app.routers.team import open_invite
from app.routers.team import token_hash as invite_token_hash

router = APIRouter(prefix="/auth", tags=["auth"])
bearer_scheme = HTTPBearer()

# Tighter than the API-wide default (app.rate_limit.limiter's own
# default_limits) — this is the credential-stuffing/brute-force surface,
# the one place the platform default isn't tight enough on its own.
# slowapi keys every one of these by client IP (get_remote_address),
# independent from the per-user identity these routes are busy verifying.
_AUTH_LIMIT = settings.rate_limit_auth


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
@limiter.limit(_AUTH_LIMIT)
def dev_login(request: Request, payload: DevLoginRequest) -> DevLoginResponse:
    """Stands in for Clerk's hosted sign-in UI so the rest of this scaffold
    is testable without a live Clerk application. 404s outside
    environment == "local" — see app/auth/identity.py::issue_dev_identity_token.
    """
    return DevLoginResponse(identity_token=issue_dev_identity_token(payload.email))


# --- real signup / login ----------------------------------------------------


class SignupRequest(BaseModel):
    # Required unless joining through an invite (app/routers/team.py), which names the organisation itself.
    organization_name: str | None = None
    invite_token: str | None = None
    # Real Clerk session tokens don't reliably carry an email claim (no
    # custom JWT template configured) — the frontend already has the real
    # address via Clerk's own useUser() hook, so it's passed explicitly
    # here rather than relying on VerifiedIdentity.email, which stays a
    # best-effort fallback (see the identity.email-or-placeholder line
    # below) for callers that don't have this instead (e.g. a script
    # hitting this endpoint directly with a dev-login token).
    email: EmailStr | None = None


class SessionResponse(BaseModel):
    access_token: str
    organization_id: uuid.UUID
    role: str


async def _resolve_identity(credentials: HTTPAuthorizationCredentials) -> VerifiedIdentity:
    return verify_identity_token(credentials.credentials)


@router.post("/signup", response_model=SessionResponse)
@limiter.limit(_AUTH_LIMIT)
async def signup(
    request: Request,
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
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account already exists for this sign-in. Please sign in instead.")

    if payload.invite_token:
        org_id, role, invite = await _accept_invite(db, payload.invite_token)
    else:
        if not (payload.organization_name or "").strip():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Enter your organization's name.")
        role = await db.scalar(select(Role).where(Role.name == "client_admin"))
        if role is None:
            raise HTTPException(status_code=500, detail="client_admin role not seeded — check migrations")
        org = Organization(name=payload.organization_name.strip(), status="active", country=HOME.country, currency=HOME.currency,
                           trial_ends_at=datetime.now(timezone.utc) + timedelta(days=PILOT_DAYS))  # a new client starts on a pilot
        db.add(org)
        await db.flush()  # assigns org.id, visible to the rest of this transaction
        org_id, invite = org.id, None
        # Now that org.id exists, scope this transaction to it — the users/
        # business_profiles inserts below are RLS-checked on write (BR-009).
        await set_tenant(db, org_id)
        db.add(BusinessProfile(organization_id=org_id))

    user = User(
        organization_id=org_id,
        email=payload.email or identity.email or f"{identity.external_auth_id}@unknown.local",
        external_auth_id=identity.external_auth_id,
        role_id=role.id,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:
        # users.email is unique, and RLS stops us looking the email up first.
        # The email is typed in by the browser, so it is never grounds to
        # link this sign-in to the existing user: refuse, and roll back the
        # organisation created above so no empty workspace is left behind.
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That email is already registered under a different sign-in. "
            "Sign in the way you did before, or contact support to have it moved.",
        ) from exc
    if invite is not None:
        invite.accepted_at, invite.accepted_by = datetime.now(timezone.utc), user.id
    await db.commit()

    token = issue_app_token(user.id, org_id, role.name)
    return SessionResponse(access_token=token, organization_id=org_id, role=role.name)


async def _accept_invite(db: AsyncSession, raw_token: str) -> tuple[uuid.UUID, Role, OrganizationInvite]:
    """The invite this token opens (only its hash is stored, and only a row with that hash becomes visible: migration 0083), checked
    to be open; the session is then scoped to the invite's organisation. Refused when used, revoked, expired or suspended."""
    await db.execute(text("SELECT set_config('app.invite_token_hash', :h, true)"), {"h": invite_token_hash(raw_token)})
    invite = await db.scalar(select(OrganizationInvite).where(OrganizationInvite.token_hash == invite_token_hash(raw_token)))
    if invite is None or not open_invite(invite, datetime.now(timezone.utc)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This invite link is no longer valid. Ask your team admin for a new one.")
    await set_tenant(db, invite.organization_id)
    if await db.scalar(select(Organization.status).where(Organization.id == invite.organization_id)) == SUSPENDED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SUSPENDED_DETAIL)
    role = await db.scalar(select(Role).where(Role.name == invite.role))
    if role is None:
        raise HTTPException(status_code=500, detail=f"{invite.role} role not seeded — check migrations")
    return invite.organization_id, role, invite


class AdminSignupRequest(BaseModel):
    # Only these two are ever platform-scope (§34) — client_admin/manager/
    # viewer go through the ordinary /auth/signup instead.
    role: str = "platform_admin"


@router.post(
    "/dev-admin-signup",
    response_model=SessionResponse,
    include_in_schema=(settings.environment == "local"),
)
@limiter.limit(_AUTH_LIMIT)
async def dev_admin_signup(
    request: Request,
    payload: AdminSignupRequest,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> SessionResponse:
    """Local-only bootstrap for a platform-scope identity (super_admin/
    platform_admin) — mirrors /auth/signup, but there's no "create your
    organization" step for an admin (§9 onboarding is a client concept).
    Real Clerk deployments would gate this behind an invite-only flow or a
    one-time seed script, not a public endpoint — 404s outside
    environment == "local", same as /auth/dev-login.

    Creates (idempotently — a second call for the same identity just logs
    in) a `users` row under the reserved platform pseudo-org
    (`organizations.status = 'platform'`, seeded migration 0013) rather
    than any real client org — see app/models.py's module docstring.
    """
    if payload.role not in ("super_admin", "platform_admin"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="role must be super_admin or platform_admin")

    identity = await _resolve_identity(credentials)
    user = await create_platform_user(db, identity.external_auth_id, identity.email, payload.role)

    token = issue_app_token(user.id, user.organization_id, payload.role)
    return SessionResponse(access_token=token, organization_id=user.organization_id, role=payload.role)


async def create_platform_user(db: AsyncSession, external_auth_id: str, email: str | None, role_name: str) -> User:
    """A platform-scope user under the reserved platform pseudo-org. Shared
    by /auth/dev-admin-signup (local) and scripts/create_platform_admin.py
    (real deployments, where that endpoint 404s)."""
    await set_current_identity(db, external_auth_id)
    existing = await db.scalar(select(User).where(User.external_auth_id == external_auth_id))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Account already exists — use /auth/login")

    role = await db.scalar(select(Role).where(Role.name == role_name))
    if role is None:
        raise HTTPException(status_code=500, detail=f"{role_name} role not seeded — check migrations")

    platform_org = await db.scalar(select(Organization).where(Organization.status == "platform"))
    if platform_org is None:
        raise HTTPException(status_code=500, detail="platform pseudo-org not seeded — check migration 0013")

    await set_tenant(db, platform_org.id)
    user = User(
        organization_id=platform_org.id,
        email=email or f"{external_auth_id}@unknown.local",
        external_auth_id=external_auth_id,
        role_id=role.id,
    )
    db.add(user)
    await db.flush()
    await db.commit()
    return user


@router.post("/login", response_model=SessionResponse)
@limiter.limit(_AUTH_LIMIT)
async def login(
    request: Request,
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
    await set_tenant(db, user.organization_id)
    if await db.scalar(select(Organization.status).where(Organization.id == user.organization_id)) == SUSPENDED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=SUSPENDED_DETAIL)
    if user.status != ACTIVE_USER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=REMOVED_DETAIL)

    token = issue_app_token(user.id, user.organization_id, role_name)
    return SessionResponse(access_token=token, organization_id=user.organization_id, role=role_name)


# --- protected route, proves the whole chain works end to end --------------


class MeResponse(BaseModel):
    user_id: uuid.UUID
    organization_id: uuid.UUID
    role: str


class EmailChoices(BaseModel):
    email_alerts: bool
    email_reports: bool


class EmailChoicesIn(BaseModel):
    email_alerts: bool | None = None
    email_reports: bool | None = None


@router.get("/me/emails", response_model=EmailChoices)
async def my_email_choices(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> EmailChoices:
    """Which organization emails the signed-in user gets (alert emails, the weekly report)."""
    user = await db.get(User, current_user.user_id)
    return EmailChoices(email_alerts=user.email_alerts, email_reports=user.email_reports)


@router.patch("/me/emails", response_model=EmailChoices)
async def set_my_email_choices(
    payload: EmailChoicesIn, current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> EmailChoices:
    """Each user chooses for themselves; nobody can change another user's choice."""
    user = await db.get(User, current_user.user_id)
    for field, value in payload.model_dump(exclude_none=True).items():
        setattr(user, field, value)
    await db.commit()
    return EmailChoices(email_alerts=user.email_alerts, email_reports=user.email_reports)


@router.get("/me", response_model=MeResponse)
async def me(current_user: CurrentUser = Depends(get_current_user)) -> MeResponse:
    return MeResponse(
        user_id=current_user.user_id,
        organization_id=current_user.organization_id,
        role=current_user.role,
    )
