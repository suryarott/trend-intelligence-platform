"""Creates a platform admin in a real (Clerk) deployment — the one-time
seed script /auth/dev-admin-signup's docstring calls for. That endpoint
404s outside local dev, so without this a fresh production database has
no way to get its first admin.

The person needs a Clerk account first (they already have one if they
signed in to any environment using this Clerk application; otherwise
create one in the Clerk dashboard → Users). Afterwards they sign in at
/login with that account and land in the admin console.

    docker-compose -f docker-compose.aws.yml exec api python -m scripts.create_platform_admin you@example.com
"""

from __future__ import annotations

import argparse
import asyncio

import httpx
from fastapi import HTTPException

from app.config import settings
from app.db import fresh_worker_session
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


async def main(email: str, role: str) -> str:
    if not settings.clerk_secret_key:
        raise SystemExit("CLERK_SECRET_KEY is not set in this environment.")
    external_auth_id = clerk_user_id(email)
    async with fresh_worker_session() as db:
        try:
            await create_platform_user(db, external_auth_id, email, role)
        except HTTPException as exc:
            raise SystemExit(f"{email}: {exc.detail}")
    return f"{email} is now {role}. Sign in at /login with that Clerk account."


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("email")
    parser.add_argument("--role", choices=["platform_admin", "super_admin"], default="platform_admin")
    args = parser.parse_args()
    print(asyncio.run(main(args.email, args.role)))
