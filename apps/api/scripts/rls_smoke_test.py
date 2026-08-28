"""Sprint 0 exit criteria: "a cross-org read attempt is blocked by RLS in an
automated smoke test" (see the Build Sequence plan, Sprint 0).

Connects as the *runtime* `app_user` role — not the `postgres` superuser
migrations use — because superusers and table owners bypass row-level
security by default. Testing through `postgres` would pass even if RLS were
completely broken.

Run from apps/api, against a running Postgres:

    python -m scripts.rls_smoke_test

Or inside the compose stack:

    docker compose -f infra/docker-compose.yml exec api python -m scripts.rls_smoke_test
"""

import asyncio
import uuid

import asyncpg

from app.config import settings


async def main() -> None:
    admin_dsn = settings.database_url_admin.replace("postgresql+asyncpg://", "postgresql://")
    app_dsn = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")

    admin_conn = await asyncpg.connect(admin_dsn)
    org_a = str(uuid.uuid4())
    org_b = str(uuid.uuid4())
    try:
        role_id = await admin_conn.fetchval("SELECT id FROM roles WHERE name = 'client_admin'")
        if role_id is None:
            raise RuntimeError("Seed roles missing — run `alembic upgrade head` first.")

        await admin_conn.execute(
            "INSERT INTO organizations (id, name) VALUES ($1, 'Org A (smoke test)'), ($2, 'Org B (smoke test)')",
            org_a,
            org_b,
        )
        user_a = str(uuid.uuid4())
        user_b = str(uuid.uuid4())
        await admin_conn.execute(
            "INSERT INTO users (id, organization_id, email, role_id) VALUES ($1, $2, $3, $4)",
            user_a,
            org_a,
            f"a-{user_a}@example.com",
            role_id,
        )
        await admin_conn.execute(
            "INSERT INTO users (id, organization_id, email, role_id) VALUES ($1, $2, $3, $4)",
            user_b,
            org_b,
            f"b-{user_b}@example.com",
            role_id,
        )

        app_conn = await asyncpg.connect(app_dsn)
        try:
            async with app_conn.transaction():
                # SET/SET LOCAL don't accept bind parameters in Postgres — the value
                # must be inlined. Safe here: org_a is generated locally via uuid.uuid4(),
                # never external input. Real request-time code (app/db.py set_tenant())
                # goes through SQLAlchemy's `text()` bind params instead.
                assert uuid.UUID(org_a)  # belt-and-suspenders: refuse anything non-UUID
                await app_conn.execute(f"SET LOCAL app.current_org = '{org_a}'")

                visible = await app_conn.fetch("SELECT id, organization_id FROM users")
                visible_ids = {str(r["id"]) for r in visible}
                assert user_a in visible_ids, "FAIL: org A could not see its own user"
                assert user_b not in visible_ids, "FAIL: org A could see org B's user — RLS is not enforcing isolation"
                print("PASS: org A sees only its own users under RLS")

                try:
                    await app_conn.execute(
                        "INSERT INTO users (organization_id, email, role_id) VALUES ($1, $2, $3)",
                        org_b,
                        f"leak-{uuid.uuid4()}@example.com",
                        role_id,
                    )
                    raise AssertionError("FAIL: cross-org INSERT under org A's context was not blocked")
                except asyncpg.exceptions.InsufficientPrivilegeError:
                    print("PASS: cross-org INSERT correctly rejected by the WITH CHECK policy")
        finally:
            await app_conn.close()

        print("\nAll RLS smoke tests passed.")
    finally:
        await admin_conn.execute("DELETE FROM users WHERE organization_id IN ($1, $2)", org_a, org_b)
        await admin_conn.execute("DELETE FROM organizations WHERE id IN ($1, $2)", org_a, org_b)
        await admin_conn.close()


if __name__ == "__main__":
    asyncio.run(main())
