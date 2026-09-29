"""scripts/create_platform_admin.py: creates a platform_admin under the
platform pseudo-org for a Clerk user, and refuses a second run instead of
duplicating it. The Clerk lookup is stubbed (no network)."""

import uuid

import pytest

from scripts import create_platform_admin as script


async def test_create_platform_admin(admin_conn, monkeypatch):
    clerk_id = f"user_test_{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(script.settings, "clerk_secret_key", "sk_test_stub")
    monkeypatch.setattr(script, "clerk_user_id", lambda email: clerk_id)
    try:
        message = await script.main("first-admin@example.com", "platform_admin")
        assert "platform_admin" in message

        row = await admin_conn.fetchrow(
            "SELECT r.name AS role, o.status AS org_status, u.email FROM users u "
            "JOIN roles r ON r.id = u.role_id JOIN organizations o ON o.id = u.organization_id "
            "WHERE u.external_auth_id = $1",
            clerk_id,
        )
        assert dict(row) == {"role": "platform_admin", "org_status": "platform", "email": "first-admin@example.com"}

        with pytest.raises(SystemExit, match="already exists"):
            await script.main("first-admin@example.com", "platform_admin")
        assert await admin_conn.fetchval("SELECT count(*) FROM users WHERE external_auth_id = $1", clerk_id) == 1
    finally:
        await admin_conn.execute("DELETE FROM users WHERE external_auth_id = $1", clerk_id)
