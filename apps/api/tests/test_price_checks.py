"""Competitor price checks end to end against the database: the shared price cache (one paid
search serves every client tracking the same phrase), per-client tracking and position,
refresh timing, spend caps and the kill switch. The DataForSEO API is faked, answering with a
real response captured in the phase 0 data check (tests/fixtures/competitor_pricing/)."""

import dataclasses
import itertools
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException

from app.auth.dependencies import CurrentUser
from app.config import settings
from app import plans
from app.connectors import dataforseo_merchant as merchant
from app.db import fresh_worker_session, set_tenant
from app.routers import pricing
from app.tasks import price_checks as checks

RESULT = json.loads(
    (Path(__file__).parent / "fixtures" / "competitor_pricing" / "google_us_cricket_bat.json").read_text(encoding="utf-8")
)["tasks"][0]["result"][0]
OWN_PRICE = 65.39


class FakeDataForSEO:
    """Posts a task, then answers it from RESULT (or with an error code)."""

    def __init__(self):
        self.ids = itertools.count(1)
        self.posted = []  # task_post payloads
        self.pending_polls_left = 0
        self.fail_with: int | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/task_post"):
            self.posted.append(json.loads(request.content)[0])
            return httpx.Response(200, json={"status_code": 20000, "tasks": [
                {"id": f"t{next(self.ids)}", "status_code": 20100, "status_message": "Task Created.", "cost": 0.002}]})
        tid = path.rsplit("/", 1)[1]
        if self.pending_polls_left:
            return httpx.Response(200, json={"status_code": 20000, "tasks": [{"id": tid, "status_code": 40602, "status_message": "Task In Queue."}]})
        if self.fail_with:
            return httpx.Response(200, json={"status_code": 20000, "tasks": [{"id": tid, "status_code": self.fail_with, "status_message": "Search failed."}]})
        return httpx.Response(200, json={"status_code": 20000, "tasks": [{"id": tid, "status_code": 20000, "status_message": "Ok.", "result": [RESULT]}]})


@pytest.fixture
def dfs(monkeypatch):
    monkeypatch.setattr(settings, "dataforseo_login", "test-login")
    monkeypatch.setattr(settings, "dataforseo_password", "test-password")
    monkeypatch.setattr(settings, "competitor_pricing_enabled", True)
    monkeypatch.setattr(settings, "competitor_pricing_markets", "US")
    monkeypatch.setattr(settings, "price_checks_per_day", 10_000)  # the real table may hold other runs' rows today
    fake = FakeDataForSEO()
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    monkeypatch.setattr(checks, "MerchantAPI", lambda: merchant.MerchantAPI(client))
    return fake


@pytest.fixture
async def world(admin_conn, make_org):
    """Makes orgs and priced products, and removes the shared cache rows the test created."""
    keywords: list[str] = []

    async def product(org_id, price=OWN_PRICE, keyword=None, status="active", name="Premium Kashmir Willow Cricket Bat"):
        keyword = keyword or f"cricket bat {uuid.uuid4().hex[:8]}"
        keywords.append(keyword)
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status, price, attributes) "
            "VALUES ($1, $2, $3, 'manual', $4, $5, $6::jsonb) RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}", status, price, json.dumps({"search_query": [keyword]}),
        )
        return pid, keyword

    def user(org_id):
        return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")

    yield type("World", (), {"org": staticmethod(make_org), "product": staticmethod(product), "user": staticmethod(user)})
    for kw in keywords:
        await admin_conn.execute("DELETE FROM merchant_search_prices WHERE keyword = $1", kw)


async def call(org_id, fn, *args):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await fn(*args, db)


async def position(world, org_id, pid):
    return await call(org_id, lambda p, u, db: pricing.get_price_position(p, u, db), pid, world.user(org_id))


async def track(world, org_id, pid):
    return await call(org_id, lambda p, u, db: pricing.start_price_tracking(p, u, db), pid, world.user(org_id))


async def poll():
    return await checks._poll()  # its MerchantAPI is the fake, see the dfs fixture


async def age_reading(admin_conn, keyword, days=0, hours=0):
    delta = timedelta(days=days, hours=hours)
    await admin_conn.execute(
        "UPDATE merchant_search_prices SET created_at = created_at - $2::interval, captured_at = captured_at - $2::interval WHERE keyword = $1",
        keyword, delta,
    )


# --- sharing and per-client position -----------------------------------------------------


async def test_two_clients_tracking_the_same_phrase_share_one_paid_search(world, dfs, admin_conn):
    org_a, org_b = await world.org(), await world.org()
    pid_a, keyword = await world.product(org_a, price=65.39)
    pid_b, _ = await world.product(org_b, price=300.0, keyword=keyword)
    try:
        waiting = await track(world, org_a, pid_a)
        assert waiting.state == "waiting" and waiting.tracked and len(dfs.posted) == 1
        assert dfs.posted[0]["keyword"] == keyword and dfs.posted[0]["location_code"] == 2840 and dfs.posted[0]["depth"] == 20

        also_waiting = await track(world, org_b, pid_b)  # the first search is still pending: no second paid call
        assert also_waiting.state == "waiting" and len(dfs.posted) == 1

        assert await poll() == {"advanced": 1, "failed": 0}
        a, b = await position(world, org_a, pid_a), await position(world, org_b, pid_b)
        assert (a.state, b.state) == ("ready", "ready") and a.market == b.market  # the same market reading
        assert (a.own["position"], b.own["position"]) == ("typical", "high")  # compared with each client's own price
        assert a.market["offers_used"] == 48 and a.market["confidence"] == "high" and a.checked_at is not None
        assert a.closest_matches[0]["match"] == 1.0 and len(a.cheapest_offers) == 10
        assert a.cheapest_offers == sorted(a.cheapest_offers, key=lambda o: o["price"])
        assert await admin_conn.fetchval("SELECT count(*) FROM merchant_search_prices WHERE keyword = $1", keyword) == 1
        assert float(await admin_conn.fetchval("SELECT cost_usd FROM merchant_search_prices WHERE keyword = $1", keyword)) == 0.002

        again = await track(world, org_a, pid_a)  # tracking again costs nothing: the reading is fresh
        assert again.state == "ready" and len(dfs.posted) == 1
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = ANY($1)", [org_a, org_b])


async def test_a_clients_currency_that_differs_from_the_market_is_flagged_not_compared(world, dfs, admin_conn):
    org = await world.org()
    pid, _ = await world.product(org)
    await admin_conn.execute("UPDATE organizations SET currency = 'GBP' WHERE id = $1", org)
    try:
        await track(world, org, pid)
        await poll()
        result = await position(world, org, pid)
        assert result.state == "ready" and result.own is None and result.own_note == "currency_mismatch" and result.market["currency"] == "USD"
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


async def test_a_product_without_a_price_shows_the_market_and_asks_for_the_price(world, dfs, admin_conn):
    org = await world.org()
    pid, _ = await world.product(org, price=None)
    try:
        await track(world, org, pid)
        await poll()
        result = await position(world, org, pid)
        assert result.state == "ready" and result.own is None and result.own_note == "no_price"
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


# --- isolation and states ------------------------------------------------------------------


async def test_one_client_cannot_see_or_read_another_clients_tracking(world, dfs, admin_conn):
    org_a, org_b = await world.org(), await world.org()
    pid_a, _ = await world.product(org_a)
    try:
        await track(world, org_a, pid_a)
        with pytest.raises(HTTPException) as err:
            await position(world, org_b, pid_a)  # B asks about A's product
        assert err.value.status_code == 404
        async with fresh_worker_session() as db:
            await set_tenant(db, org_b)
            from sqlalchemy import select
            from app.models import ProductPriceTracking
            assert (await db.execute(select(ProductPriceTracking))).scalars().all() == []
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org_a)


async def test_untracked_unavailable_market_and_watchlist_products(world, dfs, admin_conn):
    org = await world.org()
    pid, _ = await world.product(org)
    idea, _ = await world.product(org, status="watchlist")
    assert (await position(world, org, pid)).state == "not_tracked"
    with pytest.raises(HTTPException) as err:
        await position(world, org, idea)  # market ideas are not catalogue products
    assert err.value.status_code == 404

    await admin_conn.execute("UPDATE organizations SET country = 'DE', currency = 'EUR' WHERE id = $1", org)  # measured, but not switched on
    assert (await position(world, org, pid)).state == "unavailable"
    with pytest.raises(HTTPException) as err:
        await track(world, org, pid)
    assert err.value.status_code == 400 and dfs.posted == []


async def test_stopping_removes_tracking_and_deleting_the_product_removes_it_too(world, dfs, admin_conn):
    org = await world.org()
    pid, _ = await world.product(org)
    other, _ = await world.product(org)
    await track(world, org, pid)
    await track(world, org, other)
    await call(org, lambda p, u, db: pricing.stop_price_tracking(p, u, db), pid, world.user(org))
    assert (await position(world, org, pid)).state == "not_tracked"
    await admin_conn.execute("DELETE FROM products WHERE id = $1", other)  # the product page's delete
    assert await admin_conn.fetchval("SELECT count(*) FROM product_price_tracking WHERE organization_id = $1", org) == 0


async def test_history_is_oldest_first_and_the_30_day_change_uses_an_earlier_reading(world, dfs, admin_conn):
    org = await world.org()
    pid, keyword = await world.product(org)
    now = datetime.now(timezone.utc)

    def offers(median):  # 5 priced offers around `median`
        return json.dumps([{"title": f"Bat {i}", "price": median * f, "currency": "USD", "seller": f"S{i}"} for i, f in enumerate((0.8, 0.9, 1.0, 1.1, 1.2))])

    for days_ago, median in ((60, 100), (20, 120), (0, 90)):
        await admin_conn.execute(
            "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, offers, offers_count, currency, captured_at, created_at) "
            "VALUES ($1, 2840, 'en', 'done', $2::jsonb, 5, 'USD', $3, $3)", keyword, offers(median), now - timedelta(days=days_ago),
        )
    await admin_conn.execute(
        "INSERT INTO product_price_tracking (product_id, organization_id, keyword, location_code, language_code, currency) VALUES ($1, $2, $3, 2840, 'en', 'USD')",
        pid, org, keyword,
    )
    try:
        result = await position(world, org, pid)
        assert [round(h["median"]) for h in result.history] == [100, 120, 90]
        assert result.change_30d["pct"] == pytest.approx(-25.0, abs=0.1)  # 120 -> 90
        assert result.change_90d["pct"] == pytest.approx(-10.0, abs=0.1)  # 100 -> 90
        assert len(dfs.posted) == 0  # a fresh reading exists, nothing was bought
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


async def test_too_few_offers_is_reported_as_not_enough_to_compare(world, dfs, admin_conn):
    org = await world.org()
    pid, keyword = await world.product(org)
    await admin_conn.execute(
        "INSERT INTO merchant_search_prices (keyword, location_code, language_code, status, offers, offers_count, currency, captured_at) "
        "VALUES ($1, 2840, 'en', 'done', $2::jsonb, 2, 'USD', now())", keyword,
        json.dumps([{"title": "A", "price": 10, "currency": "USD", "seller": "X"}, {"title": "B", "price": 12, "currency": "USD", "seller": "Y"}]),
    )
    try:
        await track(world, org, pid)
        result = await position(world, org, pid)
        assert result.state == "insufficient" and "2 priced offers" in result.message and result.market is None
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


# --- the hourly planner -----------------------------------------------------------------------


async def test_the_planner_reuses_fresh_readings_and_refreshes_a_week_old_one(world, dfs, admin_conn):
    org = await world.org()
    pid, keyword = await world.product(org)
    try:
        await track(world, org, pid)
        await poll()
        assert len(dfs.posted) == 1

        result = await checks._plan()
        assert (result["posted"], len(dfs.posted)) == (0, 1)  # fresh: nothing is bought

        await age_reading(admin_conn, keyword, days=8)
        result = await checks._plan()
        assert result["posted"] == 1 and len(dfs.posted) == 2  # a week old: one new search
        assert (await position(world, org, pid)).state == "ready"  # the old reading still shows while the new one is pending

        assert (await checks._plan())["posted"] == 0  # the new one is pending: not bought twice
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


async def test_the_planner_skips_suspended_clients_and_switched_off_markets(world, dfs, admin_conn, monkeypatch):
    org = await world.org()
    pid, keyword = await world.product(org)
    try:
        await track(world, org, pid)
        await poll()
        await age_reading(admin_conn, keyword, days=8)

        await admin_conn.execute("UPDATE organizations SET status = 'suspended' WHERE id = $1", org)
        assert (await checks._plan())["posted"] == 0
        await admin_conn.execute("UPDATE organizations SET status = 'active' WHERE id = $1", org)

        monkeypatch.setattr(settings, "competitor_pricing_markets", "UK")  # US is switched off again
        assert (await checks._plan())["posted"] == 0
        monkeypatch.setattr(settings, "competitor_pricing_markets", "US")
        assert (await checks._plan())["posted"] == 1
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


# --- spend limits --------------------------------------------------------------------------------


async def test_the_kill_switch_stops_new_tracking_and_the_planner(world, dfs, admin_conn, monkeypatch):
    org = await world.org()
    pid, _ = await world.product(org)
    monkeypatch.setattr(settings, "competitor_pricing_enabled", False)
    with pytest.raises(HTTPException) as err:
        await track(world, org, pid)
    assert err.value.status_code == 503 and dfs.posted == []
    assert "switched off" in (await checks._plan())["skipped"]


async def test_the_daily_search_cap_is_a_hard_stop_but_tracking_still_starts(world, dfs, admin_conn, monkeypatch):
    org = await world.org()
    first, kw1 = await world.product(org)
    second, kw2 = await world.product(org)
    try:
        used = await admin_conn.fetchval("SELECT count(*) FROM merchant_search_prices WHERE created_at >= date_trunc('day', now())")
        monkeypatch.setattr(settings, "price_checks_per_day", used + 1)
        await track(world, org, first)
        assert len(dfs.posted) == 1
        waiting = await track(world, org, second)  # over the cap: followed, but nothing is bought
        assert waiting.state == "waiting" and waiting.tracked and len(dfs.posted) == 1
        result = await checks._plan()
        assert "Daily limit" in result["stopped"] and len(dfs.posted) == 1
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


async def test_the_tracked_products_cap_per_client(world, dfs, admin_conn, monkeypatch):
    org = await world.org()
    first, _ = await world.product(org)
    second, _ = await world.product(org)
    monkeypatch.setitem(plans.PLANS, "pilot", dataclasses.replace(plans.PLANS["pilot"], price_tracked=1))  # the plan's cap
    try:
        await track(world, org, first)
        with pytest.raises(HTTPException) as err:
            await track(world, org, second)
        assert err.value.status_code == 402 and "up to 1 products" in err.value.detail
        await track(world, org, first)  # re-following one already followed is not a new slot
        await call(org, lambda p, u, db: pricing.stop_price_tracking(p, u, db), first, world.user(org))
        await track(world, org, second)  # the slot is free again
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


# --- failures --------------------------------------------------------------------------------------


async def test_a_failed_search_is_shown_and_not_retried_straight_away(world, dfs, admin_conn):
    org = await world.org()
    pid, keyword = await world.product(org)
    dfs.fail_with = 40501
    try:
        await track(world, org, pid)
        await poll()
        failed = await position(world, org, pid)
        assert failed.state == "failed" and "40501" in failed.message

        assert (await checks._plan())["posted"] == 0 and len(dfs.posted) == 1  # too soon to pay again
        await age_reading(admin_conn, keyword, hours=7)
        dfs.fail_with = None
        assert (await checks._plan())["posted"] == 1 and len(dfs.posted) == 2
        await poll()
        assert (await position(world, org, pid)).state == "ready"
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)


async def test_a_search_still_pending_after_two_hours_is_given_up_on(world, dfs, admin_conn):
    org = await world.org()
    pid, keyword = await world.product(org)
    dfs.pending_polls_left = 99
    try:
        await track(world, org, pid)
        await poll()
        assert await admin_conn.fetchval("SELECT status FROM merchant_search_prices WHERE keyword = $1", keyword) == "pending"
        await age_reading(admin_conn, keyword, hours=3)
        await admin_conn.execute("UPDATE merchant_search_prices SET captured_at = NULL WHERE keyword = $1", keyword)
        await poll()
        row = await admin_conn.fetchrow("SELECT status, error FROM merchant_search_prices WHERE keyword = $1", keyword)
        assert row["status"] == "failed" and "in time" in row["error"]
    finally:
        await admin_conn.execute("DELETE FROM product_price_tracking WHERE organization_id = $1", org)
