"""Demand sensing against the database: a product's own sales, its Google search reading and a matched trend turn into
events; the same kind is not raised again for four weeks; events reach the client only through an alert rule they set up
for it; and the endpoints, roles and isolation between clients."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest

from app.auth.dependencies import CurrentUser
from app.auth.session import issue_app_token
from app.db import fresh_worker_session, set_tenant
from app.routers import demand_events as api
from app.tasks import demand_sensing as job

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
KEYWORD = "kashmir willow cricket bat"


@pytest.fixture
async def world(admin_conn, make_org):
    cleanup_keywords: list[str] = []

    async def product(org_id, name="Kashmir Willow Cricket Bat", weekly=None, surge=None, weeks=12):
        """`weekly` units a week for `weeks` complete weeks; the last week sells `surge` instead when given."""
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, $2, $3, 'manual', 'active') RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}")
        if weekly is not None:
            start = THIS_MONDAY - timedelta(weeks=weeks)
            for w in range(weeks):
                units = surge if (surge is not None and w == weeks - 1) else weekly
                for d in range(7):
                    await admin_conn.execute(
                        "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                        org_id, pid, start + timedelta(weeks=w, days=d), units // 7 + (1 if d < units % 7 else 0), f"{pid}:{w}:{d}")
        return pid

    async def reading(keyword, score=80.0, direction="rising", momentum=0.4, yoy=0.3, age_days=1):
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)
        await admin_conn.execute(
            "INSERT INTO keyword_market_trends (keyword, status, source, score, direction, metrics, fetched_at) VALUES ($1, 'ok', 'test', $2, $3, $4::jsonb, $5)",
            keyword, score, direction, json.dumps({"momentum_4w": momentum, "yoy": yoy}), datetime.now(timezone.utc) - timedelta(days=age_days))
        cleanup_keywords.append(keyword)

    async def real_user(org_id, role="client_admin"):
        uid = await admin_conn.fetchval(
            "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
            org_id, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
        return CurrentUser(user_id=uid, organization_id=org_id, role=role)

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "reading": staticmethod(reading), "real_user": staticmethod(real_user)})
    for keyword in cleanup_keywords:
        await admin_conn.execute("DELETE FROM keyword_market_trends WHERE keyword = $1", keyword)


async def sense(org_id, today=TODAY):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        events = await job.sense_org(db, org_id, today)
        await db.commit()
        return [(e.kind, e.headline, e.details) for e in events]


def user(org_id):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")


async def call(org_id, fn, *args, **kwargs):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await fn(*args, db=db, **kwargs)


# --- detecting ---------------------------------------------------------------------------------------------------


async def test_a_week_far_above_the_usual_becomes_a_sales_surge_event_once(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80, surge=128)
    events = await sense(org)
    assert [e[0] for e in events] == ["sales_surge"]
    assert events[0][1] == "Selling 60% faster than usual: 128 last week against about 80." and events[0][2]["usual"] == 80
    row = await admin_conn.fetchrow("SELECT kind, period_start, notify_status, acknowledged_at FROM demand_events WHERE product_id = $1", pid)
    assert (row["kind"], row["period_start"], row["acknowledged_at"]) == ("sales_surge", THIS_MONDAY, None)
    assert await sense(org) == []  # running again the same day adds nothing


async def test_a_steady_product_a_young_product_and_a_product_without_sales_raise_nothing(world):
    org = await world.org()
    await world.product(org, name="Steady", weekly=80)
    await world.product(org, name="Young", weekly=80, surge=200, weeks=5)
    await world.product(org, name="No sales")
    assert await sense(org) == []


async def test_a_surge_is_not_raised_again_within_four_weeks_but_is_after(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80, surge=128)
    await admin_conn.execute(
        "INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline) VALUES ($1, $2, 'sales_surge', $3, 'earlier')",
        org, pid, THIS_MONDAY - timedelta(days=14))
    assert await sense(org) == []  # raised two weeks ago: quiet
    await admin_conn.execute("UPDATE demand_events SET period_start = $2 WHERE product_id = $1", pid, THIS_MONDAY - timedelta(days=35))
    assert [e[0] for e in await sense(org)] == ["sales_surge"]  # five weeks ago: fair to raise again


async def test_search_interest_surging_for_a_product_is_an_event_but_a_stale_or_seasonal_reading_is_not(world):
    org = await world.org()
    await world.product(org)
    await world.reading(KEYWORD, score=80, momentum=0.42, yoy=0.35)
    events = await sense(org)
    assert [e[0] for e in events] == ["search_surge"] and "up 42%" in events[0][1]
    other = await world.org()
    await world.product(other)
    await world.reading(KEYWORD, age_days=40)  # too old to trust
    assert await sense(other) == []
    await world.reading(KEYWORD, yoy=0.0)  # as high as last year: just the season
    assert await sense(other) == []


async def test_a_matched_trend_that_raised_the_restock_plan_is_an_event_naming_the_trend(world, admin_conn, make_trend):
    org = await world.org()
    pid = await world.product(org)
    trend = await make_trend("Whey protein isolate")
    await admin_conn.execute(
        "INSERT INTO purchase_recommendations (product_id, trend_id, organization_id, demand_uplift_multiplier, projected_demand_units, safety_stock_units, recommended_qty, "
        "risk_level, trend_driven, scoring_rules_version, rate_source) VALUES ($1, $2, $3, 1.4, 640, 160, 500, 'WARNING', true, 'v3', 'typed')", pid, trend, org)
    events = await sense(org)
    assert [e[0] for e in events] == ["trend_surge"] and "“Whey protein isolate”" in events[0][1] and "raised about 40%" in events[0][1]


# --- delivery -----------------------------------------------------------------------------------------------------


async def make_rule(admin_conn, org, metric="demand_event", kinds=None, channel="webhook"):
    rule = {"metric": metric, **({"kinds": kinds} if kinds else {})}
    return await admin_conn.fetchval(
        "INSERT INTO alert_rules (organization_id, name, rule_json, channel, webhook_url, active) VALUES ($1, 'rule', $2::jsonb, $3, 'https://example.test/hook', true) RETURNING id",
        org, json.dumps(rule), channel)


async def run_delivery(org, monkeypatch, outcome):
    sent = []

    async def stub(db, rule, message):
        sent.append(message)
        return outcome, ""

    monkeypatch.setattr(job, "_attempt_channel_delivery", stub)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        events = await job.sense_org(db, org, TODAY)
        delivered = await job.deliver_events(db, org, events)
        statuses = [e.notify_status for e in events]
        stamps = [e.notified_at for e in events]
        await db.commit()
    return delivered, statuses, stamps, sent


async def test_nobody_is_messaged_unless_they_set_up_an_alert_rule_for_demand_events(world, admin_conn, monkeypatch):
    org = await world.org()
    await world.product(org, weekly=80, surge=128)
    await make_rule(admin_conn, org, metric="opportunity")  # an ordinary opportunity rule is not an opt-in
    delivered, statuses, _, sent = await run_delivery(org, monkeypatch, "sent")
    assert (delivered, statuses, sent) == (0, ["skipped"], [])


async def test_an_opted_in_rule_delivers_the_event_with_the_product_name_and_it_is_recorded(world, admin_conn, monkeypatch):
    org = await world.org()
    await world.product(org, name="Kashmir Willow Cricket Bat", weekly=80, surge=128)
    await make_rule(admin_conn, org)
    delivered, statuses, stamps, sent = await run_delivery(org, monkeypatch, "sent")
    assert delivered == 1 and statuses == ["sent"] and stamps[0] is not None
    assert sent == ["Kashmir Willow Cricket Bat: Selling 60% faster than usual: 128 last week against about 80."]


async def test_a_failed_delivery_is_recorded_as_failed_and_not_as_sent(world, admin_conn, monkeypatch):
    org = await world.org()
    await world.product(org, weekly=80, surge=128)
    await make_rule(admin_conn, org)
    delivered, statuses, stamps, _ = await run_delivery(org, monkeypatch, "failed")
    assert (delivered, statuses, stamps) == (0, ["failed"], [None])


async def test_a_rule_limited_to_other_kinds_does_not_receive_this_event(world, admin_conn, monkeypatch):
    org = await world.org()
    await world.product(org, weekly=80, surge=128)
    await make_rule(admin_conn, org, kinds=["search_surge"])
    delivered, statuses, _, sent = await run_delivery(org, monkeypatch, "sent")
    assert (delivered, statuses, sent) == (0, ["skipped"], [])


async def test_the_daily_job_runs_over_every_active_organization(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weekly=80, surge=128)
    result = await job.sense_demand()
    assert result["events_created"] >= 1 and result["organizations_failed"] == 0
    assert await admin_conn.fetchval("SELECT count(*) FROM demand_events WHERE product_id = $1", pid) == 1


# --- the endpoints ------------------------------------------------------------------------------------------------


async def test_events_are_listed_newest_first_acknowledging_hides_them_and_one_client_never_sees_anothers(world, admin_conn):
    mine, theirs = await world.org(), await world.org()
    pid = await world.product(mine, name="Bat", weekly=80, surge=128)
    other = await world.product(mine, name="Ball")
    await world.product(theirs, weekly=80, surge=128)
    await sense(mine)
    await sense(theirs)
    await admin_conn.execute("INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline) VALUES ($1, $2, 'search_surge', $3, 'Searches up')", mine, other, THIS_MONDAY)

    listed = await call(mine, api.list_demand_events, product_id=None, include_acknowledged=False, current_user=user(mine))
    assert {e.product_name for e in listed} == {"Bat", "Ball"} and listed[0].created_at >= listed[-1].created_at
    assert [e.product_name for e in await call(mine, api.list_demand_events, product_id=pid, include_acknowledged=False, current_user=user(mine))] == ["Bat"]
    assert len(await call(theirs, api.list_demand_events, product_id=None, include_acknowledged=False, current_user=user(theirs))) == 1

    await call(mine, api.acknowledge_demand_event, listed[0].id, current_user=user(mine))
    assert len(await call(mine, api.list_demand_events, product_id=None, include_acknowledged=False, current_user=user(mine))) == 1
    everything = await call(mine, api.list_demand_events, product_id=None, include_acknowledged=True, current_user=user(mine))
    assert len(everything) == 2 and sum(e.acknowledged for e in everything) == 1


async def test_old_events_drop_off_the_list_and_another_clients_event_cannot_be_acknowledged(world, admin_conn):
    mine, theirs = await world.org(), await world.org()
    old_pid, their_pid = await world.product(mine, name="Old"), await world.product(theirs, name="Theirs")
    await admin_conn.execute("INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline, created_at) VALUES ($1, $2, 'sales_surge', $3, 'old', now() - interval '60 days')", mine, old_pid, THIS_MONDAY - timedelta(days=60))
    their_event = await admin_conn.fetchval("INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline) VALUES ($1, $2, 'sales_surge', $3, 'theirs') RETURNING id", theirs, their_pid, THIS_MONDAY)
    assert await call(mine, api.list_demand_events, product_id=None, include_acknowledged=True, current_user=user(mine)) == []
    with pytest.raises(Exception) as err:
        await call(mine, api.acknowledge_demand_event, their_event, current_user=user(mine))
    assert getattr(err.value, "status_code", None) == 404  # row-level security hides it


async def test_a_viewer_can_read_events_but_not_acknowledge_them(world, admin_conn, asgi_app):
    org = await world.org()
    pid = await world.product(org)
    event = await admin_conn.fetchval("INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline) VALUES ($1, $2, 'sales_surge', $3, 'x') RETURNING id", org, pid, THIS_MONDAY)
    viewer = issue_app_token((await world.real_user(org, "viewer")).user_id, org, "viewer")
    manager = issue_app_token((await world.real_user(org, "client_manager")).user_id, org, "client_manager")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
        assert (await client.get("/demand-events", headers=h(viewer))).status_code == 200
        assert (await client.post(f"/demand-events/{event}/acknowledge", headers=h(viewer))).status_code == 403
        assert (await client.post(f"/demand-events/{event}/acknowledge", headers=h(manager))).status_code == 204
        assert (await client.post(f"/demand-events/{uuid.uuid4()}/acknowledge", headers=h(manager))).status_code == 404
