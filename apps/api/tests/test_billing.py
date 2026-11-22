"""Billing (app/billing.py, app/billing_stripe.py, app/billing_razorpay.py, app/routers/billing.py): the Billing page's numbers,
starting a checkout, and provider webhooks that are signature-checked, applied once and turned into a plan and status."""

import hashlib
import hmac
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app import billing_stripe
from app.auth.session import issue_app_token
from app.billing import BillingNotConfiguredError, plan_for_price, plan_prices
from app.config import settings

STRIPE_SECRET = "whsec_test_secret"
RAZORPAY_SECRET = "razorpay_test_secret"


@pytest.fixture(autouse=True)
def billing_settings(monkeypatch):
    monkeypatch.setattr(settings, "market", "US")
    monkeypatch.setattr(settings, "billing_plan_prices", "starter=price_s,growth=price_g,scale=price_x")
    monkeypatch.setattr(settings, "stripe_webhook_secret", STRIPE_SECRET)
    monkeypatch.setattr(settings, "razorpay_webhook_secret", RAZORPAY_SECRET)


@pytest.fixture
async def events(admin_conn):
    """Event ids used by a test, removed afterwards (billing_events is platform-wide, so make_org does not clear it)."""
    used: list[str] = []
    yield used
    await admin_conn.execute("DELETE FROM billing_events WHERE event_id = ANY($1)", used)


def _client(asgi_app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test")


async def _member(admin_conn, org_id, role="client_admin"):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email, external_auth_id) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3, $4) RETURNING id",
        org_id, role, f"{uuid.uuid4().hex[:8]}@example.com", f"clerk_{uuid.uuid4().hex[:8]}")
    return {"Authorization": f"Bearer {issue_app_token(uid, org_id, role)}"}


def _stripe_subscription_event(events, org_id, event_type="customer.subscription.updated", status="active", price="price_g",
                               created=None):
    event_id = f"evt_{uuid.uuid4().hex[:12]}"
    events.append(event_id)
    period_end = int(time.time()) + 30 * 86400
    return {"id": event_id, "type": event_type, "created": created or int(time.time()), "data": {"object": {
        "id": "sub_123", "customer": "cus_123", "status": status, "metadata": {"organization_id": str(org_id)},
        "items": {"data": [{"price": {"id": price}, "current_period_end": period_end}]},
    }}}


def _stripe_signed(event, secret=STRIPE_SECRET):
    body = json.dumps(event).encode()
    timestamp = int(time.time())
    signature = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256).hexdigest()
    return body, {"Stripe-Signature": f"t={timestamp},v1={signature}", "Content-Type": "application/json"}


def _razorpay_signed(events, org_id, event_name, notes=None, plan_id="plan_g"):
    event_id = f"evt_{uuid.uuid4().hex[:12]}"
    events.append(event_id)
    body = json.dumps({"entity": "event", "event": event_name, "created_at": int(time.time()), "payload": {"subscription": {"entity": {
        "id": "sub_rzp", "plan_id": plan_id, "customer_id": "cust_rzp", "current_end": int(time.time()) + 86400,
        "notes": {"organization_id": str(org_id)} if notes is None else notes,
    }}}}).encode()
    signature = hmac.new(RAZORPAY_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Razorpay-Signature": signature, "X-Razorpay-Event-Id": event_id, "Content-Type": "application/json"}


async def _org_billing(admin_conn, org_id):
    return await admin_conn.fetchrow(
        "SELECT plan, billing_status, billing_provider, billing_customer_id, billing_subscription_id, current_period_end "
        "FROM organizations WHERE id = $1", org_id)


def test_plan_prices_are_read_from_settings_and_checked(monkeypatch):
    assert plan_prices() == {"starter": "price_s", "growth": "price_g", "scale": "price_x"}
    assert plan_for_price("price_x") == "scale"
    monkeypatch.setattr(settings, "billing_plan_prices", "growth")
    with pytest.raises(BillingNotConfiguredError):
        plan_prices()
    monkeypatch.setattr(settings, "billing_plan_prices", "enterprise=price_e")  # admins grant it, clients never buy it
    with pytest.raises(BillingNotConfiguredError):
        plan_prices()


async def test_a_stripe_subscription_event_sets_the_plan_once(make_org, admin_conn, asgi_app, events):
    org = await make_org()
    body, headers = _stripe_signed(_stripe_subscription_event(events, org))
    async with _client(asgi_app) as c:
        first = await c.post("/billing/webhooks/stripe", content=body, headers=headers)
        again = await c.post("/billing/webhooks/stripe", content=body, headers=headers)  # Stripe redelivers until it sees a 2xx
    assert first.status_code == 200 and first.json() == {"applied": True}
    assert again.status_code == 200 and again.json() == {"applied": False}
    row = await _org_billing(admin_conn, org)
    assert (row["plan"], row["billing_status"], row["billing_provider"]) == ("growth", "active", "stripe")
    assert (row["billing_customer_id"], row["billing_subscription_id"]) == ("cus_123", "sub_123") and row["current_period_end"]


async def test_stripe_statuses_become_grace_and_then_lapsed(make_org, admin_conn, asgi_app, events):
    org = await make_org()
    async with _client(asgi_app) as c:
        for event_type, status in (("customer.subscription.updated", "past_due"), ("customer.subscription.deleted", "canceled")):
            body, headers = _stripe_signed(_stripe_subscription_event(events, org, event_type, status))
            assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).status_code == 200
            assert (await _org_billing(admin_conn, org))["billing_status"] == status
        body, headers = _stripe_signed(_stripe_subscription_event(events, org, status="incomplete"))
        assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).json() == {"applied": False}


async def test_stripe_webhooks_without_a_valid_signature_are_refused(make_org, admin_conn, asgi_app, events):
    org = await make_org()
    body, headers = _stripe_signed(_stripe_subscription_event(events, org), secret="whsec_someone_else")
    async with _client(asgi_app) as c:
        assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).status_code == 401
        assert (await c.post("/billing/webhooks/stripe", content=body)).status_code == 401
        assert (await c.post("/billing/webhooks/razorpay", content=body)).status_code == 404  # a US server has no Razorpay
    assert (await _org_billing(admin_conn, org))["billing_status"] == "none"


async def test_a_stripe_event_for_an_unknown_price_fails_loudly_so_stripe_retries(make_org, asgi_app, events):
    org = await make_org()
    body, headers = _stripe_signed(_stripe_subscription_event(events, org, price="price_unknown"))
    async with _client(asgi_app) as c:
        refused = await c.post("/billing/webhooks/stripe", content=body, headers=headers)
    assert refused.status_code == 400 and "price_unknown" in refused.json()["detail"]


async def test_checkout_completed_names_the_customer_and_subscription(make_org, admin_conn, asgi_app, events):
    org = await make_org()
    events.append("evt_checkout_" + uuid.uuid4().hex[:8])
    body, headers = _stripe_signed({"id": events[-1], "type": "checkout.session.completed", "created": int(time.time()), "data": {"object": {
        "client_reference_id": str(org), "customer": "cus_9", "subscription": "sub_9", "payment_status": "paid"}}})
    async with _client(asgi_app) as c:
        assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).status_code == 200
    row = await _org_billing(admin_conn, org)
    assert (row["billing_status"], row["billing_customer_id"], row["plan"]) == ("active", "cus_9", "pilot")


async def test_a_checkout_whose_payment_has_not_cleared_changes_nothing(make_org, admin_conn, asgi_app, events):
    org = await make_org()
    events.append("evt_checkout_" + uuid.uuid4().hex[:8])
    body, headers = _stripe_signed({"id": events[-1], "type": "checkout.session.completed", "created": int(time.time()), "data": {"object": {
        "client_reference_id": str(org), "customer": "cus_9", "subscription": "sub_9", "payment_status": "unpaid"}}})
    async with _client(asgi_app) as c:
        assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).json() == {"applied": False}
    assert (await _org_billing(admin_conn, org))["billing_status"] == "none"


async def test_an_older_event_delivered_late_never_undoes_a_newer_one(make_org, admin_conn, asgi_app, events):
    org = await make_org()
    now = int(time.time())
    deleted = _stripe_subscription_event(events, org, "customer.subscription.deleted", "canceled", created=now)
    late = _stripe_subscription_event(events, org, "customer.subscription.updated", "past_due", created=now - 60)
    async with _client(asgi_app) as c:
        for event, applied in ((deleted, True), (late, False)):
            body, headers = _stripe_signed(event)
            assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).json() == {"applied": applied}
        body, headers = _stripe_signed(late)  # its redelivery is recognised as already seen
        assert (await c.post("/billing/webhooks/stripe", content=body, headers=headers)).json() == {"applied": False}
    assert (await _org_billing(admin_conn, org))["billing_status"] == "canceled"


async def test_razorpay_events_on_an_india_server(make_org, admin_conn, asgi_app, events, monkeypatch):
    monkeypatch.setattr(settings, "market", "IN")
    monkeypatch.setattr(settings, "billing_plan_prices", "starter=plan_s,growth=plan_g,scale=plan_x")
    org = await make_org()
    async with _client(asgi_app) as c:
        for event_name, status in (("subscription.activated", "active"), ("subscription.pending", "past_due"),
                                   ("subscription.halted", "canceled")):
            body, headers = _razorpay_signed(events, org, event_name)
            assert (await c.post("/billing/webhooks/razorpay", content=body, headers=headers)).status_code == 200
            row = await _org_billing(admin_conn, org)
            assert (row["billing_status"], row["plan"], row["billing_provider"]) == (status, "growth", "razorpay")
        body, headers = _razorpay_signed(events, org, "subscription.charged", notes=[])  # Razorpay's empty notes are a list
        assert (await c.post("/billing/webhooks/razorpay", content=body, headers=headers)).status_code == 400
        headers["X-Razorpay-Signature"] = "0" * 64
        assert (await c.post("/billing/webhooks/razorpay", content=body, headers=headers)).status_code == 401
        assert (await c.post("/billing/webhooks/stripe", content=body)).status_code == 404


async def test_the_billing_page_shows_the_plan_and_what_is_used(make_org, admin_conn, asgi_app):
    org = await make_org()
    headers = await _member(admin_conn, org, role="viewer")
    await admin_conn.execute("INSERT INTO products (organization_id, name) VALUES ($1, 'Mug'), ($1, 'Cap')", org)
    async with _client(asgi_app) as c:
        page = (await c.get("/billing", headers=headers)).json()
    assert (page["plan"], page["access"], page["provider"], page["can_manage"]) == ("pilot", "active", "stripe", False)
    assert page["products"] == {"used": 2, "limit": 15} and page["users"] == {"used": 1, "limit": 5}
    assert [p["key"] for p in page["plans"]] == ["starter", "growth", "scale"] and all(p["purchasable"] for p in page["plans"])


async def test_checkout_sends_the_organisation_to_stripe_with_its_id(make_org, admin_conn, asgi_app, monkeypatch):
    org = await make_org()
    headers = await _member(admin_conn, org)
    sent: list[dict] = []

    async def create_async(params):
        sent.append(params)
        return SimpleNamespace(url="https://checkout.stripe.test/s/1")

    fake = SimpleNamespace(v1=SimpleNamespace(checkout=SimpleNamespace(sessions=SimpleNamespace(create_async=create_async))))
    monkeypatch.setattr(billing_stripe, "_client", lambda: fake)
    async with _client(asgi_app) as c:
        started = await c.post("/billing/checkout", headers=headers, json={"plan": "scale"})
        assert (await c.post("/billing/checkout", headers=headers, json={"plan": "enterprise"})).status_code == 400
        viewer = await _member(admin_conn, org, role="viewer")
        assert (await c.post("/billing/checkout", headers=viewer, json={"plan": "scale"})).status_code == 403
    assert started.status_code == 200 and started.json()["url"] == "https://checkout.stripe.test/s/1"
    params = sent[0]
    assert params["line_items"] == [{"price": "price_x", "quantity": 1}] and params["client_reference_id"] == str(org)
    assert params["subscription_data"]["metadata"] == {"organization_id": str(org), "plan": "scale"}


async def test_checkout_without_a_stripe_key_says_payment_is_not_set_up(make_org, admin_conn, asgi_app, monkeypatch):
    monkeypatch.setattr(settings, "stripe_secret_key", "")
    org = await make_org()
    headers = await _member(admin_conn, org)
    async with _client(asgi_app) as c:
        refused = await c.post("/billing/checkout", headers=headers, json={"plan": "growth"})
        await admin_conn.execute("UPDATE organizations SET billing_status = 'active' WHERE id = $1", org)
        twice = await c.post("/billing/checkout", headers=headers, json={"plan": "growth"})
    assert refused.status_code == 503 and "isn't set up" in refused.json()["detail"]
    assert twice.status_code == 409


async def test_an_admin_grants_a_plan_but_not_over_a_paid_subscription(make_org, admin_conn, asgi_app):
    org = await make_org()
    platform_org = await admin_conn.fetchval("SELECT id FROM organizations WHERE status = 'platform' LIMIT 1")
    admin_id = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'platform_admin'), $2) RETURNING id",
        platform_org, f"{uuid.uuid4().hex[:8]}@example.com")
    headers = {"Authorization": f"Bearer {issue_app_token(admin_id, platform_org, 'platform_admin')}"}
    ends = (datetime.now(timezone.utc) + timedelta(days=14)).isoformat()
    try:
        await admin_conn.execute("UPDATE organizations SET billing_status = 'canceled' WHERE id = $1", org)
        async with _client(asgi_app) as c:
            granted = await c.put(f"/admin/organizations/{org}/plan", headers=headers, json={"plan": "pilot", "trial_ends_at": ends})
            assert granted.status_code == 200 and granted.json()["plan"] == "pilot" and granted.json()["billing_status"] == "none"
            await admin_conn.execute("UPDATE organizations SET billing_status = 'active' WHERE id = $1", org)
            refused = await c.put(f"/admin/organizations/{org}/plan", headers=headers, json={"plan": "enterprise"})
        assert refused.status_code == 409
    finally:
        await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", admin_id)
        await admin_conn.execute("DELETE FROM users WHERE id = $1", admin_id)
