"""Team: who is in the client's organisation, and invites for colleagues (migration 0083).

A client admin invites by email and role; the invite is a link with a random token (only its SHA-256 is stored), emailed when email
is set up and always shown once to the admin so it can be sent by hand. Signing up through the link joins this organisation
(app/routers/auth.py signup). An invite is single-use, expires after INVITE_DAYS, and can be revoked.

  GET    /team                    members and open invites (any role sees them; only admins change them)
  POST   /team/invites            invite a colleague (client admin)
  DELETE /team/invites/{id}       revoke an open invite (client admin)
"""

from __future__ import annotations

import hashlib
import html
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_ADMIN_ONLY, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.email import EmailDeliveryError, EmailNotConfiguredError, app_url, send_email
from app.models import Organization, OrganizationInvite, Role, User

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/team", tags=["team"])
INVITE_DAYS = 14
ROLES = ("client_admin", "client_manager", "viewer")


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invite_link(token: str) -> str:
    return app_url(f"/signup?invite={token}")


def open_invite(invite: OrganizationInvite, now: datetime) -> bool:
    return invite.accepted_at is None and invite.revoked_at is None and invite.expires_at > now


class Member(BaseModel):
    email: str
    role: str
    status: str
    joined_at: datetime


class InviteOut(BaseModel):
    id: uuid.UUID
    email: str
    role: str
    created_at: datetime
    expires_at: datetime


class TeamOut(BaseModel):
    members: list[Member]
    invites: list[InviteOut]  # open ones only


class InviteIn(BaseModel):
    email: EmailStr
    role: Literal["client_admin", "client_manager", "viewer"] = "client_manager"


class InviteCreated(InviteOut):
    link: str  # shown once: the token is not stored
    emailed: bool


def _invite_out(i: OrganizationInvite) -> InviteOut:
    return InviteOut(id=i.id, email=i.email, role=i.role, created_at=i.created_at, expires_at=i.expires_at)


@router.get("", response_model=TeamOut)
async def get_team(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> TeamOut:
    now = datetime.now(timezone.utc)
    users = (await db.execute(select(User, Role.name).join(Role, Role.id == User.role_id).order_by(User.created_at))).all()
    invites = (await db.execute(select(OrganizationInvite).order_by(OrganizationInvite.created_at.desc()))).scalars().all()
    return TeamOut(
        members=[Member(email=u.email, role=role, status=u.status, joined_at=u.created_at) for u, role in users],
        invites=[_invite_out(i) for i in invites if open_invite(i, now)],
    )


@router.post("/invites", response_model=InviteCreated, status_code=status.HTTP_201_CREATED)
async def create_invite(
    payload: InviteIn,
    current_user: CurrentUser = Depends(require_role(*CLIENT_ADMIN_ONLY)),
    db: AsyncSession = Depends(get_db),
) -> InviteCreated:
    email = payload.email.strip().lower()
    now = datetime.now(timezone.utc)
    members = (await db.execute(select(User.email))).scalars().all()
    if email in {m.lower() for m in members}:
        raise HTTPException(status.HTTP_409_CONFLICT, "That person is already in your team.")
    for old in (await db.execute(select(OrganizationInvite).where(OrganizationInvite.email == email))).scalars().all():
        if open_invite(old, now):
            old.revoked_at = now  # a new invite replaces the open one, so only the newest link works
    token = secrets.token_urlsafe(32)
    invite = OrganizationInvite(organization_id=current_user.organization_id, email=email, role=payload.role, token_hash=token_hash(token),
                                invited_by=current_user.user_id, created_at=now, expires_at=now + timedelta(days=INVITE_DAYS))
    db.add(invite)
    await db.flush()
    org = await db.get(Organization, current_user.organization_id)
    await db.commit()
    link = invite_link(token)
    emailed = False
    try:
        await send_email([email], subject=f"You're invited to {org.name} on Nexsys", html=(
            f"<p>You've been invited to join <strong>{html.escape(org.name)}</strong> on Nexsys Trend Intelligence.</p>"
            f'<p><a href="{html.escape(link, quote=True)}">Accept the invite</a> (the link works once and expires in {INVITE_DAYS} days).</p>'))
        emailed = True
    except (EmailNotConfiguredError, EmailDeliveryError) as exc:
        logger.info("team invite: not emailed (%s); the admin has the link", exc)
    return InviteCreated(**_invite_out(invite).model_dump(), link=link, emailed=emailed)


@router.delete("/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invite(
    invite_id: uuid.UUID,
    current_user: CurrentUser = Depends(require_role(*CLIENT_ADMIN_ONLY)),
    db: AsyncSession = Depends(get_db),
) -> Response:
    invite = await db.get(OrganizationInvite, invite_id)
    if invite is None:  # row-level security: another organisation's invite is not found either
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found")
    if invite.accepted_at is None and invite.revoked_at is None:
        invite.revoked_at = datetime.now(timezone.utc)
        await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
