"""The launch forecast through the forecast endpoint and the Monday job, against the database: a product with a launch date
and no sales of its own is forecast from the client's similar products lined up by their own launch (given, or read from a
first sale well after the data begins), never from another client's, and saved to the ledger as basis 'launch'."""

import uuid
from datetime import date, timedelta

import pytest

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.launch_forecast import LAUNCH_VERSION
from app.routers import forecasting as api
from app.tasks import forecasting as snapshot_job

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
LAUNCH = THIS_MONDAY + timedelta(weeks=3)


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, name, weekly=0, weeks=0, launch_date=None, category="apparel"):
        """Sales of `weekly` units a week (spread over the days) for the last `weeks` complete weeks."""
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status, category, launch_date) VALUES ($1, $2, $3, 'manual', 'active', $4, $5) RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}", category, launch_date)
        start = THIS_MONDAY - timedelta(weeks=weeks)
        for w in range(weeks):
            for d in range(7):
                await admin_conn.execute(
                    "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                    org_id, pid, start + timedelta(weeks=w, days=d), weekly // 7, f"{pid}:{w}:{d}")
        return pid

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product)})


def user(org_id):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role="client_admin")


async def forecast(org_id, product_id):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await api.get_product_forecast(product_id, current_user=user(org_id), db=db)


async def _catalogue(world, org):
    await world.product(org, "Old saree", weekly=70, weeks=40)  # selling since the data begins: no visible launch
    await world.product(org, "Kurta A", weekly=42, weeks=20, launch_date=THIS_MONDAY - timedelta(weeks=20))  # given
    await world.product(org, "Kurta B", weekly=84, weeks=30)  # first sale 10 weeks after the data begins: read as its launch
    await world.product(org, "Blender", weekly=500, weeks=30, category="home")  # not alike


async def test_a_product_before_launch_is_forecast_from_the_clients_look_alikes_by_weeks_since_their_launch(world):
    org, other = await world.org(), await world.org()
    await _catalogue(world, org)
    await world.product(other, "Someone else's kurta", weekly=7000, weeks=20, launch_date=THIS_MONDAY - timedelta(weeks=20))
    new = await world.product(org, "New kurta", launch_date=LAUNCH)

    result = await forecast(org, new)
    assert result.state == "insufficient" and result.early is None
    launch = result.launch
    assert launch["basis"] == "launch" and launch["engine_version"] == LAUNCH_VERSION and launch["launch_date"] == LAUNCH.isoformat()
    assert {(a["name"], a["launch_source"]) for a in launch["analogs"]} == {("Kurta A", "given"), ("Kurta B", "first_sale")}
    first = launch["forecast"][0]
    assert (first["week_start"], first["week_of_launch"]) == (LAUNCH.isoformat(), 1)
    assert (first["low"], first["high"]) == (42.0, 84.0) and first["units"] in (42.0, 84.0)
    assert launch["total"]["weeks"] == len(launch["forecast"]) == 12


async def test_no_launch_date_or_too_few_look_alikes_is_no_launch_forecast(world):
    org = await world.org()
    await world.product(org, "Old saree", weekly=70, weeks=40)
    await world.product(org, "Kurta A", weekly=42, weeks=20, launch_date=THIS_MONDAY - timedelta(weeks=20))
    undated = await world.product(org, "Undated kurta")
    dated = await world.product(org, "Dated kurta", launch_date=LAUNCH)
    assert (await forecast(org, undated)).launch is None
    assert (await forecast(org, dated)).launch is None  # only one look-alike with a known launch


async def test_the_monday_job_saves_the_launch_forecast_for_the_ledger(world, admin_conn):
    org = await world.org()
    await _catalogue(world, org)
    new = await world.product(org, "New kurta", launch_date=LAUNCH)
    result = await snapshot_job.snapshot_forecasts()
    assert result["launch_forecasts_saved"] >= 1
    rows = await admin_conn.fetch("SELECT week_start, step, basis, method, engine_version, naive_units FROM product_forecasts WHERE product_id = $1 ORDER BY week_start", new)
    assert len(rows) == 12 and rows[0]["week_start"] == LAUNCH
    assert {(r["basis"], r["method"], r["engine_version"]) for r in rows} == {("launch", "launch look-alikes", LAUNCH_VERSION)}
    assert {r["step"] for r in rows} == {None} and {r["naive_units"] for r in rows} == {None}
