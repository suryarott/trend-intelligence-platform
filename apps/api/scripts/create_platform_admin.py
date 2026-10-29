"""Creates a platform admin in a real (Clerk) deployment — the one-time
seed script /auth/dev-admin-signup's docstring calls for. That endpoint
404s outside local dev, so without this a fresh production database has
no way to get its first admin.

The person needs a Clerk account first (they already have one if they
signed in to any environment using this Clerk application; otherwise
create one in the Clerk dashboard → Users). Afterwards they sign in at
/login with that account and land in the admin console.

    docker-compose -f docker-compose.aws.yml exec api python -m scripts.create_platform_admin you@example.com

When that person already signed up as a client (one account per Clerk user), --promote moves their account to the platform
pseudo-org with the admin role instead. Their old workspace and its data stay, without that member. They sign out and in again.
"""

from __future__ import annotations

import argparse
import asyncio

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from app.config import settings
from app.db import fresh_worker_session, set_current_identity, set_tenant
from app.models import Organization, Role, User
from app.routers.auth import create_platform_user


def clerk_user_id(email: str) -> str:
    response = httpx.get(
        "https://api.clerk.com/v1/users",
        params={"email_address": email},
        headers={"Authorization": f"Bearer {settings.clerk_secret_key}"},
        timeout=20,
    )
    response.raise_for_status()
    users = response.json()
    if len(users) != 1:
        raise SystemExit(f"Expected one Clerk user for {email}, found {len(users)}. Create it in the Clerk dashboard → Users.")
    return users[0]["id"]


async def promote(db, external_auth_id: str, role_name: str) -> str:
    """Moves an existing account to the platform pseudo-org with a platform role; returns the organisation it left."""
    await set_current_identity(db, external_auth_id)  # the users policy shows your own row whatever its org (migration 0002)
    user = await db.scalar(select(User).where(User.external_auth_id == external_auth_id))
    if user is None:
        raise SystemExit("No account for this Clerk user yet: run without --promote.")
    role = await db.scalar(select(Role).where(Role.name == role_name))
    platform_org = await db.scalar(select(Organization).where(Organization.status == "platform"))
    if role is None or platform_org is None:
        raise SystemExit("Roles or the platform pseudo-org are not seeded: check migrations.")
    left = user.organization_id
    await set_tenant(db, platform_org.id)  # the policy's WITH CHECK only accepts a row in the current org
    user.organization_id, user.role_id = platform_org.id, role.id
    await db.commit()
    return str(left)


async def main(email: str, role: str, promote_existing: bool = False) -> str:
    if not settings.clerk_secret_key:
        raise SystemExit("CLERK_SECRET_KEY is not set in this environment.")
    external_auth_id = clerk_user_id(email)
    async with fresh_worker_session() as db:
        if promote_existing:
            left = await promote(db, external_auth_id, role)
            return f"{email} is now {role} (left organization {left}, kept with its data). Sign out and sign in again at /login."
        try:
            await create_platform_user(db, external_auth_id, email, role)
        except HTTPException as exc:
            raise SystemExit(f"{email}: {exc.detail}")
    return f"{email} is now {role}. Sign in at /login with that Clerk account."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email")
    parser.add_argument("--role", choices=["platform_admin", "super_admin"], default="platform_admin")
    parser.add_argument("--promote", action="store_true", help="the person already has a (client) account: move it to admin")
    args = parser.parse_args()
    print(asyncio.run(main(args.email, args.role, args.promote)))
