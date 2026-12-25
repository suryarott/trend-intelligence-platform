"""Plan limits (app/plans.py, app/plan_limits.py): products, users and lapsed billing. The price-tracking cap is in
tests/test_price_checks.py::test_the_tracked_products_cap_per_client."""

import dataclasses
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import plans
from app.auth.session import issue_app_token
from app.config import settings
from app.db import fresh_worker_session
from app.org_status import active_organization_ids
from app.plans import ACTIVE, GRACE, LAPSED, access_state, get_plan
from app.tasks import catalog as catalog_task

NOW = datetime(2026, 11, 22, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """No LLM calls and no Celery broker in tests."""

    class _NoLLM:
        async def extract_attributes(self, text):
            raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: _NoLLM())
    from app.routers import products as products_router
    from app.tasks import client_graph

    monkeypatch.setattr(products_router, "get_llm_client", lambda: _NoLLM())
    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def payments_connected(monkeypatch):
    """Clients can pay here, so a pilot does end; the tests of a server without payments undo it."""
    monkeypatch.setattr(settings, "market", "US")
    monkeypatch.setattr(settings, "billing_plan_prices", "growth=price_1")
    monkeypatch.setattr(settings, "stripe_secret_key", "sk_unit")
    monkeypatch.setattr(settings, "stripe_webhook_secret", "whsec_unit")


def _tiny_pilot(monkeypatch, **limits):
    monkeypatch.setitem(plans.PLANS, "pilot", dataclasses.replace(plans.PLANS["pilot"], **limits))


async def _admin(admin_conn, org_id):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email, external_auth_id) VALUES ($1, (SELECT id FROM roles WHERE name = 'client_admin'), $2, $3) RETURNING id",
        org_id, f"{uuid.uuid4().hex[:8]}@example.com", f"clerk_{uuid.uuid4().hex[:8]}")
    return uid, {"Authorization": f"Bearer {issue_app_token(uid, org_id, 'client_admin')}"}


def _client(asgi_app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test")


async def _lapse(admin_conn, org_id):
    await admin_conn.execute("UPDATE organizations SET trial_ends_at = now() - interval '1 day' WHERE id = $1", org_id)


def test_access_follows_the_subscription_and_the_pilot_end():
    yesterday, tomorrow = NOW - timedelta(days=1), NOW + timedelta(days=1)
    assert access_state("pilot", "none", None, NOW) == ACTIVE  # existing clients: a pilot with no end
    assert access_state("pilot", "none", tomorrow, NOW) == ACTIVE
    assert access_state("pilot", "none", yesterday, NOW) == LAPSED
    assert access_state("growth", "active", None, NOW) == ACTIVE
    assert access_state("growth", "past_due", None, NOW) == GRACE  # the provider is retrying the card
    assert access_state("growth", "canceled", None, NOW) == LAPSED
    assert access_state("enterprise", "none", yesterday, NOW) == ACTIVE  # granted by an admin, invoiced by hand
    with pytest.raises(ValueError):
        get_plan("platinum")


@pytest.mark.parametrize("missing", ["billing_plan_prices", "stripe_secret_key", "stripe_webhook_secret"])
def test_a_pilot_does_not_end_while_clients_have_no_way_to_pay(monkeypatch, missing):
    monkeypatch.setattr(settings, missing, "")
    yesterday = NOW - timedelta(days=1)
    assert access_state("pilot", "none", yesterday, NOW) == ACTIVE
    assert access_state("growth", "canceled", None, NOW) == LAPSED  # a real cancellation still counts


def test_each_market_needs_its_own_providers_keys(monkeypatch):
    monkeypatch.setattr(settings, "market", "IN")
    assert not plans.payments_connected()  # Stripe's keys do not help India
    for key in ("razorpay_key_id", "razorpay_key_secret", "razorpay_webhook_secret"):
        monkeypatch.setattr(settings, key, "x")
    assert plans.payments_connected()


async def test_job_loops_keep_an_ended_pilot_while_clients_have_no_way_to_pay(make_org, admin_conn, monkeypatch):
    monkeypatch.setattr(settings, "stripe_secret_key", "")
    ended, canceled = await make_org(), await make_org()
    await _lapse(admin_conn, ended)
    await admin_conn.execute("UPDATE organizations SET plan = 'growth', billing_status = 'canceled' WHERE id = $1", canceled)
    async with fresh_worker_session() as db:
        active = set((await db.execute(active_organization_ids())).scalars().all())
    assert ended in active and canceled not in active


async def test_job_loops_skip_lapsed_organisations_and_agree_with_access_state(make_org, admin_conn):
    running, ended, canceled, retrying = await make_org(), await make_org(), await make_org(), await make_org()
    await _lapse(admin_conn, ended)
    await admin_conn.execute("UPDATE organizations SET plan = 'growth', billing_status = 'canceled' WHERE id = $1", canceled)
    await admin_conn.execute("UPDATE organizations SET plan = 'growth', billing_status = 'past_due' WHERE id = $1", retrying)
    async with fresh_worker_session() as db:
        active = set((await db.execute(active_organization_ids())).scalars().all())
    assert running in active and retrying in active
    assert ended not in active and canceled not in active
    for org_id in (running, ended, canceled, retrying):
        row = await admin_conn.fetchrow("SELECT plan, billing_status, trial_ends_at FROM organizations WHERE id = $1", org_id)
        assert (access_state(row["plan"], row["billing_status"], row["trial_ends_at"], datetime.now(timezone.utc)) != LAPSED) == (org_id in active)


async def test_adding_a_product_past_the_plan_limit_says_to_upgrade(make_org, admin_conn, asgi_app, monkeypatch):
    _tiny_pilot(monkeypatch, products=1)
    org = await make_org()
    _, headers = await _admin(admin_conn, org)
    await admin_conn.execute("INSERT INTO products (organization_id, name, status) VALUES ($1, 'idea', 'watchlist')", org)  # market ideas never count
    async with _client(asgi_app) as c:
        assert (await c.post("/products", headers=headers, json={"name": "Mug"})).status_code == 201
        refused = await c.post("/products", headers=headers, json={"name": "Bottle"})
    assert refused.status_code == 402 and "up to 1 products" in refused.json()["detail"] and "Billing" in refused.json()["detail"]


async def test_a_lapsed_organisation_can_sign_in_but_not_add_products(make_org, admin_conn, asgi_app):
    org = await make_org()
    _, headers = await _admin(admin_conn, org)
    await _lapse(admin_conn, org)
    async with _client(asgi_app) as c:
        assert (await c.get("/products", headers=headers)).status_code == 200
        refused = await c.post("/products", headers=headers, json={"name": "Mug"})
    assert refused.status_code == 402 and "subscription has ended" in refused.json()["detail"]


async def test_a_market_idea_made_a_catalogue_product_counts_toward_the_limit(make_org, admin_conn, asgi_app, monkeypatch):
    _tiny_pilot(monkeypatch, products=1)
    org = await make_org()
    _, headers = await _admin(admin_conn, org)
    await admin_conn.execute("INSERT INTO products (organization_id, name) VALUES ($1, 'Mug')", org)
    idea = await admin_conn.fetchval("INSERT INTO products (organization_id, name, status) VALUES ($1, 'idea', 'watchlist') RETURNING id", org)
    async with _client(asgi_app) as c:
        assert (await c.patch(f"/products/{idea}", headers=headers, json={"name": "Idea, renamed"})).status_code == 200
        refused = await c.patch(f"/products/{idea}", headers=headers, json={"status": "active"})
    assert refused.status_code == 402 and "up to 1 products" in refused.json()["detail"]
    assert await admin_conn.fetchval("SELECT status FROM products WHERE id = $1", idea) == "watchlist"


async def test_a_lapsed_organisation_cannot_start_following_a_price(make_org, admin_conn, asgi_app, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "competitor_pricing_enabled", True)
    org = await make_org()
    _, headers = await _admin(admin_conn, org)
    pid = await admin_conn.fetchval("INSERT INTO products (organization_id, name) VALUES ($1, 'Mug') RETURNING id", org)
    await _lapse(admin_conn, org)
    async with _client(asgi_app) as c:
        refused = await c.post(f"/products/{pid}/price-tracking", headers=headers)
    assert refused.status_code == 402 and "subscription has ended" in refused.json()["detail"]


async def test_a_catalogue_upload_adds_up_to_the_limit_and_names_each_row_left_out(make_org, admin_conn, monkeypatch):
    _tiny_pilot(monkeypatch, products=2)
    org = await make_org()
    await admin_conn.execute("INSERT INTO products (organization_id, name, sku) VALUES ($1, 'Old mug', 'M1')", org)
    upload_id = await admin_conn.fetchval(
        "INSERT INTO catalog_uploads (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org)
    await catalog_task._parse_catalog_csv(str(upload_id), str(org), "SKU,Name\nM1,Mug renamed\nB1,Bottle\nC1,Cap\n")
    names = {r["name"] for r in await admin_conn.fetch("SELECT name FROM products WHERE organization_id = $1", org)}
    assert names == {"Mug renamed", "Bottle"}  # an update by SKU never needs room
    errors = (await admin_conn.fetchrow("SELECT errors FROM catalog_uploads WHERE id = $1", upload_id))["errors"]
    assert "Row 4: not added" in errors and "up to 2 products" in errors


async def test_invites_hold_seats_and_a_replaced_invite_gives_its_seat_back(make_org, admin_conn, asgi_app, monkeypatch):
    _tiny_pilot(monkeypatch, users=2)
    org = await make_org()
    _, headers = await _admin(admin_conn, org)
    try:
        async with _client(asgi_app) as c:
            assert (await c.post("/team/invites", headers=headers, json={"email": "a@example.com", "role": "viewer"})).status_code == 201
            assert (await c.post("/team/invites", headers=headers, json={"email": "a@example.com", "role": "viewer"})).status_code == 201
            refused = await c.post("/team/invites", headers=headers, json={"email": "b@example.com", "role": "viewer"})
        assert refused.status_code == 402 and "2 users" in refused.json()["detail"]
    finally:
        await admin_conn.execute("DELETE FROM audit_logs WHERE organization_id = $1", org)
        await admin_conn.execute("DELETE FROM organization_invites WHERE organization_id = $1", org)


async def test_restoring_a_member_needs_a_free_seat(make_org, admin_conn, asgi_app, monkeypatch):
    _tiny_pilot(monkeypatch, users=1)
    org = await make_org()
    _, headers = await _admin(admin_conn, org)
    gone = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email, status) VALUES ($1, (SELECT id FROM roles WHERE name = 'viewer'), $2, 'removed') RETURNING id",
        org, f"{uuid.uuid4().hex[:8]}@example.com")
    try:
        async with _client(asgi_app) as c:
            refused = await c.post(f"/team/members/{gone}/restore", headers=headers)
        assert refused.status_code == 402 and "1 user," in refused.json()["detail"]
    finally:
        await admin_conn.execute("DELETE FROM audit_logs WHERE organization_id = $1", org)
