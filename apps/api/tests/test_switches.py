"""The admin on/off switch for the upload analysis (app/switches.py, migration 0060): only platform admins can flip it, a
flip is audited, an analysis that is switched off refuses new runs for every client (over HTTP too) and works again when
switched back on, and a switch that is missing or cannot be read counts as on."""

import uuid

import json

import httpx
import pytest

from app import pipeline, switches
from app.auth.session import issue_app_token
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.tasks import onboarding

import app.worker  # noqa: F401 — loads the task modules in the order the worker does


async def user_token(admin_conn, org, role):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
        org, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return uid, issue_app_token(uid, org, role)


@pytest.fixture
async def analysis_switch(admin_conn):
    """The real row, put back as found (and its updated_by cleared, which points at a test user) after the test."""
    before = await admin_conn.fetchrow("SELECT enabled FROM platform_switches WHERE name = $1", switches.ANALYSIS)
    yield
    await admin_conn.execute("DELETE FROM platform_switches WHERE name = $1", switches.ANALYSIS)
    await admin_conn.execute("INSERT INTO platform_switches (name, enabled) VALUES ($1, $2)", switches.ANALYSIS, True if before is None else before["enabled"])


async def start_run(org):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        run = await pipeline.create_run(db, org, "manual")
        await db.commit()
        return run.id


async def test_only_platform_admins_can_see_or_flip_it_and_a_flip_is_audited(admin_conn, make_org, asgi_app, analysis_switch):
    org = await make_org()
    _, client_token = await user_token(admin_conn, org, "client_admin")
    admin_id, admin_token = await user_token(admin_conn, org, "platform_admin")
    headers = lambda t: {"Authorization": f"Bearer {t}"}  # noqa: E731
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            assert (await client.get("/admin/switches", headers=headers(client_token))).status_code == 403
            assert (await client.put(f"/admin/switches/{switches.ANALYSIS}", json={"enabled": False}, headers=headers(client_token))).status_code == 403
            listed = (await client.get("/admin/switches", headers=headers(admin_token))).json()
            assert [(s["name"], s["enabled"]) for s in listed] == [(switches.ANALYSIS, True), (switches.AMAZON, True), (switches.AMAZON_REVIEWS, False), (switches.AMAZON_BESTSELLERS, True), (switches.FIRECRAWL, False), (switches.FLIPKART, False), (switches.RANK_NEW_PHRASES, False), (switches.GOOGLE_RANKS, False), (switches.META_ADS, False), (switches.SCRAPE_FEED, False)]  # the reviews, store, Flipkart, rank tracker new phrases, Google ranks, Meta ads and scraper-feed reads are seeded OFF
            assert (await client.put("/admin/switches/nothing", json={"enabled": False}, headers=headers(admin_token))).status_code == 404
            off = await client.put(f"/admin/switches/{switches.ANALYSIS}", json={"enabled": False}, headers=headers(admin_token))
            assert off.status_code == 200 and off.json()["enabled"] is False
            assert (await client.get("/admin/switches", headers=headers(admin_token))).json()[0]["enabled"] is False
        assert await admin_conn.fetchval("SELECT updated_by FROM platform_switches WHERE name = $1", switches.ANALYSIS) == admin_id
        assert await admin_conn.fetchval("SELECT details_json->>'name' FROM audit_logs WHERE actor_user_id = $1 AND action = 'switch.off'", admin_id) == switches.ANALYSIS
    finally:
        await admin_conn.execute("UPDATE platform_switches SET updated_by = NULL WHERE name = $1", switches.ANALYSIS)
        await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", admin_id)


async def test_switched_off_the_analysis_refuses_new_runs_and_works_again_when_switched_on(admin_conn, make_org, asgi_app, analysis_switch, monkeypatch):
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    monkeypatch.setattr(onboarding.run_onboarding_pipeline_task, "delay", lambda *a: None)
    org = await make_org()
    _, token = await user_token(admin_conn, org, "client_manager")
    await admin_conn.execute("UPDATE platform_switches SET enabled = false WHERE name = $1", switches.ANALYSIS)
    with pytest.raises(pipeline.RunRefused) as refused:
        await start_run(org)
    assert refused.value.reason == "paused" and "paused by the platform" in refused.value.message
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        reply = await client.post("/pipeline/run", headers={"Authorization": f"Bearer {token}"})
    assert reply.status_code == 503 and "paused" in reply.json()["detail"]
    assert await admin_conn.fetchval("SELECT count(*) FROM onboarding_runs WHERE organization_id = $1", org) == 0  # nothing was started or spent
    await admin_conn.execute("UPDATE platform_switches SET enabled = true WHERE name = $1", switches.ANALYSIS)
    assert await start_run(org)


async def test_a_missing_or_unreadable_switch_counts_as_on(admin_conn, analysis_switch):
    await admin_conn.execute("DELETE FROM platform_switches WHERE name = $1", switches.ANALYSIS)
    async with fresh_worker_session() as db:
        assert await switches.is_on(db, switches.ANALYSIS) is True  # no row: on

        async def broken(*a, **kw):
            raise RuntimeError("database hiccup")

        db.scalar = broken
        assert await switches.is_on(db, switches.ANALYSIS) is True  # unreadable: on, with a log


async def test_a_paused_analysis_is_visible_to_clients_and_an_upload_says_why_instead_of_starting(admin_conn, make_org, asgi_app, analysis_switch, monkeypatch):
    from app.tasks import catalog as catalog_task, client_graph, onboarding
    from tests.test_catalog_and_sales import _upload

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)  # CI has no Redis
    started = []

    async def fake_start(org_id, trigger, upload_id=None, user_id=None):
        started.append(org_id)

    monkeypatch.setattr(onboarding, "start_onboarding_run", fake_start)
    monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
    org = await make_org()
    _, token = await user_token(admin_conn, org, "client_admin")

    async def paused():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            reply = await client.get("/pipeline/state", headers={"Authorization": f"Bearer {token}"})
        assert reply.status_code == 200
        return reply.json()["paused"]

    try:
        assert await paused() is False
        await admin_conn.execute("UPDATE platform_switches SET enabled = false WHERE name = $1", switches.ANALYSIS)
        assert await paused() is True  # the Admin switch
        up = await _upload(admin_conn, "catalog_uploads", org, "name,description\nTrail Runner,Light shoe\n", catalog_task._parse_catalog_csv)
        assert up["status"] == "completed" and up["success_count"] == 1 and started == []  # imported, but nothing was started
        notes = json.loads(up["errors"]) if isinstance(up["errors"], str) else up["errors"]
        assert any(n["severity"] == "warning" and "paused by the platform" in n["message"] for n in notes)
        await admin_conn.execute("UPDATE platform_switches SET enabled = true WHERE name = $1", switches.ANALYSIS)
        monkeypatch.setattr(settings, "onboarding_pipeline_enabled", False)
        assert await paused() is True  # the environment flag counts too
        monkeypatch.setattr(settings, "onboarding_pipeline_enabled", True)
        assert await paused() is False
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org)
