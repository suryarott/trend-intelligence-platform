"""Admin -> Sources on/off (app/routers/admin_sources.py): only platform admins can see or flip a source, a flip sets an honest
status (DISABLED off, STUB on for an engine source until a real pickup is seen) and is audited, an unknown source is 404 and a
source that is not toggleable is 400. Uses the scraper's `scrape_meta_ads` row (migration 0107), put back as found."""

import uuid

import httpx
import pytest

from app.auth.session import issue_app_token
from app.ingestion.sources import SOURCE_SCRAPE_META_ADS


async def _token(admin_conn, org, role):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
        org, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return uid, {"Authorization": f"Bearer {issue_app_token(uid, org, role)}"}


@pytest.fixture
async def meta_ads_source(admin_conn):
    before = await admin_conn.fetchrow("SELECT id, status, enabled FROM trend_sources WHERE name = $1", SOURCE_SCRAPE_META_ADS)
    assert before is not None, "migration 0107 seeds the scrape_meta_ads source"
    yield before["id"]
    await admin_conn.execute("UPDATE trend_sources SET status = $2, enabled = $3 WHERE id = $1", before["id"], before["status"], before["enabled"])


async def test_only_platform_admins_flip_a_source_and_each_flip_sets_its_status_and_is_audited(admin_conn, make_org, asgi_app, meta_ads_source):
    org = await make_org()
    _, client_headers = await _token(admin_conn, org, "client_admin")
    admin_id, admin_headers = await _token(admin_conn, org, "platform_admin")
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.get("/admin/sources", headers=client_headers)).status_code == 403
            assert (await client.put(f"/admin/sources/{meta_ads_source}", json={"enabled": False}, headers=client_headers)).status_code == 403
            listed = {s["name"]: s for s in (await client.get("/admin/sources", headers=admin_headers)).json()}
            assert listed[SOURCE_SCRAPE_META_ADS]["toggleable"] is True
            off = (await client.put(f"/admin/sources/{meta_ads_source}", json={"enabled": False}, headers=admin_headers)).json()
            assert (off["enabled"], off["status"]) == (False, "DISABLED")
            on = (await client.put(f"/admin/sources/{meta_ads_source}", json={"enabled": True}, headers=admin_headers)).json()
            assert (on["enabled"], on["status"]) == (True, "STUB")
            assert (await client.put(f"/admin/sources/{uuid.uuid4()}", json={"enabled": True}, headers=admin_headers)).status_code == 404
        actions = await admin_conn.fetch("SELECT action FROM audit_logs WHERE actor_user_id = $1 ORDER BY created_at", admin_id)
        assert [a["action"] for a in actions] == ["source.disable", "source.enable"]
    finally:
        await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", admin_id)


async def test_a_source_that_is_not_toggleable_is_refused(admin_conn, make_org, asgi_app):
    org = await make_org()
    admin_id, admin_headers = await _token(admin_conn, org, "platform_admin")
    name = f"test_untoggleable_{uuid.uuid4().hex[:6]}"
    source_id = await admin_conn.fetchval(
        "INSERT INTO trend_sources (name, category, status, enabled) VALUES ($1, 'social', 'STUB', true) RETURNING id", name)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            refused = await client.put(f"/admin/sources/{source_id}", json={"enabled": False}, headers=admin_headers)
        assert refused.status_code == 400
        assert await admin_conn.fetchval("SELECT enabled FROM trend_sources WHERE id = $1", source_id) is True
    finally:
        await admin_conn.execute("DELETE FROM trend_sources WHERE id = $1", source_id)
        await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", admin_id)
