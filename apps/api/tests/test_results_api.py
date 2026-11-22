"""GET /results/monthly against the database: a warning the client acted on counts, one they did not does not, a cancelled
order is no order, any signed-in user can read it, and one client never sees another's results."""

import json
import uuid
from datetime import date, timedelta

import httpx
import pytest

from app.auth.session import issue_app_token
from app.routers.results import first_month_start

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
STOCKOUT_WEEK = THIS_MONDAY - timedelta(weeks=8)
OVERSTOCK_WEEK = THIS_MONDAY - timedelta(weeks=10)


@pytest.mark.parametrize("today, months, expected", [
    (date(2026, 11, 22), 1, date(2026, 11, 1)),
    (date(2026, 11, 22), 6, date(2026, 6, 1)),
    (date(2026, 3, 31), 6, date(2025, 10, 1)),  # across the year
])
def test_first_month_start(today, months, expected):
    assert first_month_start(today, months) == expected


def test_first_month_start_refuses_no_months():
    with pytest.raises(ValueError):
        first_month_start(date(2026, 11, 22), 0)


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id):
        """A product that sold 3 units every day for the last 12 weeks, through yesterday, so its weeks are covered."""
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Linen Shirt', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")
        start = TODAY - timedelta(weeks=12)
        await admin_conn.executemany(
            "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, 3, 'csv_upload', $4)",
            [(org_id, pid, start + timedelta(days=d), f"{pid}:{d}") for d in range((TODAY - start).days)])
        return pid

    async def warning(org_id, pid, kind, week, details):
        await admin_conn.execute(
            "INSERT INTO demand_events (organization_id, product_id, kind, period_start, headline, details) VALUES ($1, $2, $3, $4, 'x', $5::jsonb)",
            org_id, pid, kind, week, json.dumps(details))

    async def order(org_id, pid, placed_on, status="open"):
        await admin_conn.execute(
            "INSERT INTO purchase_orders (organization_id, product_id, qty, placed_on, expected_on, status) VALUES ($1, $2, 100, $3, $4, $5)",
            org_id, pid, placed_on, placed_on + timedelta(days=14), status)

    async def token(org_id, role="viewer"):
        uid = await admin_conn.fetchval(
            "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
            org_id, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
        return issue_app_token(uid, org_id, role)

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "warning": staticmethod(warning),
                         "order": staticmethod(order), "token": staticmethod(token)})


async def get_monthly(asgi_app, token):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        return await client.get("/results/monthly", headers={"Authorization": f"Bearer {token}"})


def month(rows, day):
    return next(m for m in rows if m["month"] == day.strftime("%Y-%m"))


async def test_acted_on_warnings_count_and_the_rest_do_not(world, asgi_app):
    org = await world.org()
    avoided, ignored, cancelled = await world.product(org), await world.product(org), await world.product(org)
    for pid in (avoided, ignored, cancelled):
        await world.warning(org, pid, "stockout_risk", STOCKOUT_WEEK, {"lead_time_days": 28})
    await world.order(org, avoided, STOCKOUT_WEEK + timedelta(days=3))
    await world.order(org, cancelled, STOCKOUT_WEEK + timedelta(days=3), status="cancelled")
    sold_down = await world.product(org)  # 2 weeks named, 42 sold: 22 of the 40 extra went, more than half
    await world.warning(org, sold_down, "overstock_risk", OVERSTOCK_WEEK, {"position": 60, "excess_units": 40, "need_weeks": 2, "excess_value": 150.0})
    reordered = await world.product(org)  # sold down too, but more was ordered on top
    await world.warning(org, reordered, "overstock_risk", OVERSTOCK_WEEK, {"position": 60, "excess_units": 40, "need_weeks": 2, "excess_value": 99.0})
    await world.order(org, reordered, OVERSTOCK_WEEK + timedelta(days=5))

    res = await get_monthly(asgi_app, await world.token(org))
    assert res.status_code == 200
    body = res.json()
    assert body["currency"] == "USD"
    s = month(body["months"], STOCKOUT_WEEK)
    assert (s["stockout_warnings"], s["stockout_warnings_judged"], s["stockouts_avoided"], s["ran_out"]) == (3, 3, 1, 0)
    o = month(body["months"], OVERSTOCK_WEEK)
    assert (o["overstock_warnings"], o["dead_stock_reduced"]) == (2, 1)
    assert o["dead_stock_value"] == 150.0


async def test_a_warning_still_inside_its_window_is_not_judged(world, asgi_app):
    org = await world.org()
    pid = await world.product(org)
    await world.warning(org, pid, "stockout_risk", THIS_MONDAY, {"lead_time_days": 28})
    await world.order(org, pid, THIS_MONDAY)
    [m] = (await get_monthly(asgi_app, await world.token(org))).json()["months"]
    assert (m["stockout_warnings"], m["stockout_warnings_judged"], m["stockouts_avoided"]) == (1, 0, 0)


async def test_one_client_never_sees_anothers_results(world, asgi_app):
    mine, theirs = await world.org(), await world.org()
    pid = await world.product(theirs)
    await world.warning(theirs, pid, "stockout_risk", STOCKOUT_WEEK, {"lead_time_days": 28})
    await world.order(theirs, pid, STOCKOUT_WEEK + timedelta(days=1))
    assert (await get_monthly(asgi_app, await world.token(mine))).json()["months"] == []
    assert month((await get_monthly(asgi_app, await world.token(theirs))).json()["months"], STOCKOUT_WEEK)["stockouts_avoided"] == 1


async def test_signing_in_is_required(asgi_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/results/monthly")).status_code in (401, 403)
