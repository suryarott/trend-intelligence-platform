"""Ongoing client lifecycle: suspending a client really switches them off (sessions,
sign-in, every background job), and opportunities that stop matching what the client
sells or watches retire themselves instead of lingering on the board."""

import json
import pathlib
import uuid

import httpx
import pytest
from fastapi import HTTPException
from fastapi import Response
from fastapi.security import HTTPAuthorizationCredentials

from app.auth.dependencies import CurrentUser, get_current_user
from app.auth.identity import VerifiedIdentity
from app.auth.session import issue_app_token
from app.db import fresh_worker_session, set_tenant
from app.market_watchlist import sync_watchlist
from app.opportunity_cleanup import expire_orphaned_opportunities
from app.org_status import SUSPENDED_DETAIL
from app.routers import auth as auth_router
from app.routers import opportunities as opportunities_router
from app.routers import trends as trends_router
from app.tasks import opportunity as opportunity_task
from app.tasks.client_keywords import publish_client_seed_keywords


async def _user(admin_conn, org_id, external_id=None):
    return await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email, external_auth_id) "
        "VALUES ($1, (SELECT id FROM roles WHERE name = 'client_admin'), $2, $3) RETURNING id",
        org_id, f"{uuid.uuid4().hex[:8]}@test.invalid", external_id)


# ---------------------------------------------------------------- suspension

async def test_a_suspended_organizations_sessions_are_refused_until_it_is_reactivated(admin_conn, make_org):
    org_id = await make_org()
    user_id = await _user(admin_conn, org_id)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=issue_app_token(user_id, org_id, "client_admin"))

    async def attempt():
        async with fresh_worker_session() as db:
            return await get_current_user(creds, db)

    assert (await attempt()).organization_id == org_id
    await admin_conn.execute("UPDATE organizations SET status = 'suspended' WHERE id = $1", org_id)
    try:
        with pytest.raises(HTTPException) as err:
            await attempt()
        assert (err.value.status_code, err.value.detail) == (403, SUSPENDED_DETAIL)
    finally:
        await admin_conn.execute("UPDATE organizations SET status = 'active' WHERE id = $1", org_id)
    assert (await attempt()).user_id == user_id  # reactivated: the same token works again
    await admin_conn.execute("DELETE FROM users WHERE id = $1", user_id)


async def test_a_suspended_organizations_users_cannot_sign_in(admin_conn, make_org, monkeypatch, asgi_app):
    org_id, ext = await make_org(), f"clerk_{uuid.uuid4().hex[:8]}"
    user_id = await _user(admin_conn, org_id, ext)

    async def fake_identity(credentials):
        return VerifiedIdentity(external_auth_id=ext, email=None, provider="clerk")

    monkeypatch.setattr(auth_router, "_resolve_identity", fake_identity)

    async def login():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
            return await client.post("/auth/login", headers={"Authorization": "Bearer x"})

    try:
        assert (await login()).status_code == 200
        await admin_conn.execute("UPDATE organizations SET status = 'suspended' WHERE id = $1", org_id)
        denied = await login()
        assert (denied.status_code, denied.json()["detail"]) == (403, SUSPENDED_DETAIL)
        await admin_conn.execute("UPDATE organizations SET status = 'active' WHERE id = $1", org_id)
        assert (await login()).status_code == 200
    finally:
        await admin_conn.execute("DELETE FROM users WHERE id = $1", user_id)


async def test_a_suspended_organization_leaves_the_shared_collector_keyword_pool(admin_conn, make_org):
    live, paused = await make_org(), await make_org()
    for org, query in ((live, "livezz widget"), (paused, "pausedzz widget")):
        await admin_conn.execute(
            "INSERT INTO products (organization_id, name, source, status, attributes) VALUES ($1, 'Item', 'manual', 'active', $2::jsonb)",
            org, json.dumps({"search_query": [query]}))
    await admin_conn.execute("UPDATE organizations SET status = 'suspended' WHERE id = $1", paused)
    await admin_conn.execute("DELETE FROM collector_seed_keywords")
    try:
        await publish_client_seed_keywords()
        pool = {r["keyword"] for r in await admin_conn.fetch("SELECT keyword FROM collector_seed_keywords")}
        assert "livezz widget" in pool and "pausedzz widget" not in pool
    finally:
        await admin_conn.execute("UPDATE organizations SET status = 'active' WHERE id = $1", paused)
        await admin_conn.execute("DELETE FROM collector_seed_keywords")


def test_no_background_job_loops_over_organizations_without_the_suspended_filter():
    """A new task that selects every organization would quietly keep spending on suspended ones."""
    offenders = [p.name for p in pathlib.Path(__file__).parent.parent.joinpath("app", "tasks").glob("*.py")
                 if "select(Organization.id)" in p.read_text(encoding="utf-8")]
    assert offenders == [], f"use app.org_status.active_organization_ids(): {offenders}"


# ---------------------------------------------------- stale opportunities

async def _opportunity(admin_conn, org_id, trend_id, status="active", mapped_product=None):
    score_id = await admin_conn.fetchval(
        "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, "
        "scoring_rules_version, computed_at) VALUES ($1, $2, 60, 70, 65, 'v1', now()) RETURNING id", trend_id, org_id)
    opp_id = await admin_conn.fetchval(
        "INSERT INTO opportunities (trend_relevance_score_id, organization_id, trend_id, action, status) "
        "VALUES ($1, $2, $3, 'TEST', $4) RETURNING id", score_id, org_id, trend_id, status)
    if mapped_product:
        await admin_conn.execute(
            "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
            "VALUES ($1, $2, $3, 0.8, 0.8, 0, 1)", trend_id, mapped_product, org_id)
    return opp_id


async def _statuses(admin_conn, *ids):
    return {r["id"]: r["status"] for r in await admin_conn.fetch("SELECT id, status FROM opportunities WHERE id = ANY($1)", list(ids))}


async def test_only_unmatched_active_opportunities_expire_and_the_clients_own_decisions_stay(admin_conn, make_org, make_trend):
    org_id = await make_org()
    product = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Kettle', 'manual', 'active') RETURNING id", org_id)
    matched, orphan, acted, dismissed = [await make_trend(f"cleanup {i} {uuid.uuid4().hex[:5]}") for i in range(4)]
    still = await _opportunity(admin_conn, org_id, matched, mapped_product=product)
    gone = await _opportunity(admin_conn, org_id, orphan)
    kept_acted = await _opportunity(admin_conn, org_id, acted, status="acted")
    kept_dismissed = await _opportunity(admin_conn, org_id, dismissed, status="dismissed")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        assert await expire_orphaned_opportunities(db, org_id) == 1
        await db.commit()
    assert await _statuses(admin_conn, still, gone, kept_acted, kept_dismissed) == {
        still: "active", gone: "expired", kept_acted: "acted", kept_dismissed: "dismissed"}


async def test_changing_industries_retires_the_old_markets_opportunities_at_once(admin_conn, make_org, make_trend, monkeypatch):
    from app import market_watchlist

    class Embeddings:
        async def embed_document(self, text):
            return [0.0] * 384

    monkeypatch.setattr(market_watchlist, "get_embedding_client", lambda: Embeddings())
    org_id = await make_org()
    trend_id = await make_trend(f"creatine craze {uuid.uuid4().hex[:5]}")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        await sync_watchlist(db, org_id, ["Fitness & Gym Equipment"])
        await db.commit()
    creatine = await admin_conn.fetchval("SELECT id FROM products WHERE organization_id = $1 AND name = 'Creatine powder'", org_id)
    opp = await _opportunity(admin_conn, org_id, trend_id, mapped_product=creatine)

    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        result = await sync_watchlist(db, org_id, ["Fitness & Gym Equipment", "Pet Supplies"])  # adding keeps it
        await db.commit()
    assert result["opportunities_expired"] == 0 and (await _statuses(admin_conn, opp))[opp] == "active"

    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        result = await sync_watchlist(db, org_id, ["Pet Supplies"])  # the gym industry is dropped
        await db.commit()
    assert result["opportunities_expired"] == 1 and (await _statuses(admin_conn, opp))[opp] == "expired"

    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        board = await opportunities_router.list_opportunities(Response(), True, 50, 0, user, db)
        everything = await opportunities_router.list_opportunities(Response(), False, 50, 0, user, db)
        relevant = await trends_router.get_relevant_trends(Response(), None, None, include_ignored=True, limit=200, offset=0, current_user=user, db=db)
    assert [o.id for o in board + everything] == [] and [r.opportunity_id for r in relevant] == []  # hidden everywhere


async def test_an_expired_opportunity_comes_back_when_the_match_returns(admin_conn, make_org, make_trend):
    org_id = await make_org()
    trend_id = await make_trend(f"revival {uuid.uuid4().hex[:5]}")
    opp = await _opportunity(admin_conn, org_id, trend_id, status="expired")
    score_id = await admin_conn.fetchval("SELECT trend_relevance_score_id FROM opportunities WHERE id = $1", opp)
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        from app.models import TrendRelevanceScore

        score = await db.get(TrendRelevanceScore, score_id)
        revived = await opportunity_task._upsert_opportunity(db, score, org_id, trend_id, "ACT_NOW")
        await db.commit()
        assert (revived.id, revived.status, revived.action) == (opp, "active", "ACT_NOW")


async def test_expired_opportunities_do_not_count_against_pilot_metrics(admin_conn, admin_db, make_org, make_trend):
    from app.routers.admin_pilot_metrics import compute_pilot_metrics

    org_id = await make_org()
    kept, retired = await make_trend(f"pm kept {uuid.uuid4().hex[:5]}"), await make_trend(f"pm retired {uuid.uuid4().hex[:5]}")
    await _opportunity(admin_conn, org_id, kept, status="acted")
    await _opportunity(admin_conn, org_id, retired, status="expired")
    row = next(r for r in (await compute_pilot_metrics(admin_db, 30)).organizations if r.organization_id == org_id)
    assert (row.surfaced, row.acted, row.adoption_rate) == (1, 1, 1.0)  # not 1 of 2


async def test_product_opportunities_hide_ignore_trends_unless_asked(admin_conn, make_org, make_trend):
    org_id = await make_org()
    act, ignore = await make_trend(f"act {uuid.uuid4().hex[:5]}"), await make_trend(f"ignore {uuid.uuid4().hex[:5]}")
    kept, hidden = await _opportunity(admin_conn, org_id, act), await _opportunity(admin_conn, org_id, ignore)
    await admin_conn.execute("UPDATE opportunities SET action = 'IGNORE' WHERE id = $1", hidden)
    user = CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")

    async def ids(**kw):
        async with fresh_worker_session() as db:
            await set_tenant(db, org_id)
            args = {"action": None, "lifecycle_stage": None, "include_ignored": False, "limit": 200, "offset": 0, **kw}
            return [r.opportunity_id for r in await trends_router.get_relevant_trends(Response(), current_user=user, db=db, **args)]

    assert await ids() == [kept]
    assert set(await ids(include_ignored=True)) == {kept, hidden}
    assert await ids(action="IGNORE") == [hidden]  # filtering on IGNORE still shows them
