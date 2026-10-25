"""The early read, look-alikes and suggested stockouts through the forecast endpoints and the Monday job, against the
database: a product with 3-11 weeks gets a rough read (and is saved to the ledger), similar products of the same client
are shown beside it, and stretches with no sales are suggested as stockouts for the client to confirm or dismiss."""

import uuid
from datetime import date, timedelta

import httpx
import pytest

from app.demand_forecast import ENGINE_VERSION
from app.auth.dependencies import CurrentUser
from app.auth.session import issue_app_token
from app.db import fresh_worker_session, set_tenant
from app.outcome_ledger import score_due_outcomes
from app.routers import forecasting as api
from app.tasks import forecasting as snapshot_job

TODAY = date.today()
THIS_MONDAY = TODAY - timedelta(days=TODAY.weekday())
NEXT_MONDAY = THIS_MONDAY + timedelta(days=7)


@pytest.fixture
async def world(admin_conn, make_org):
    async def product(org_id, name="Product", weekly=80, weeks=30, category=None, gaps=(), price=None):
        """`gaps`: (week offset from the start, days) stretches with no sales rows at all."""
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status, category, price) VALUES ($1, $2, $3, 'manual', 'active', $4, $5) RETURNING id",
            org_id, name, f"SKU-{uuid.uuid4().hex[:6]}", category, price)
        start = THIS_MONDAY - timedelta(weeks=weeks)
        skip = {start + timedelta(days=o + i) for o, n in gaps for i in range(n)}
        for w in range(weeks):
            for d in range(7):
                day = start + timedelta(weeks=w, days=d)
                if day in skip:
                    continue
                units = weekly // 7 + (1 if d < weekly % 7 else 0)
                await admin_conn.execute(
                    "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                    org_id, pid, day, units, f"{pid}:{w}:{d}")
        return pid

    async def real_user(org_id, role="client_admin"):
        uid = await admin_conn.fetchval(
            "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
            org_id, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
        return CurrentUser(user_id=uid, organization_id=org_id, role=role)

    yield type("W", (), {"org": staticmethod(make_org), "product": staticmethod(product), "real_user": staticmethod(real_user)})


def user(org_id, role="client_admin"):
    return CurrentUser(user_id=uuid.uuid4(), organization_id=org_id, role=role)


async def call(org_id, fn, *args, **kwargs):
    async with fresh_worker_session() as db:
        await set_tenant(db, org_id)
        return await fn(*args, db=db, **kwargs)


# --- the early read -----------------------------------------------------------------------------------------------


async def test_a_product_with_eight_weeks_gets_a_rough_read_and_still_says_it_needs_twelve(world):
    org = await world.org()
    pid = await world.product(org, weeks=8, weekly=50)
    result = await call(org, api.get_product_forecast, pid, current_user=user(org))
    assert (result.state, result.weeks_of_history, result.weeks_needed, result.forecast) == ("insufficient", 8, 4, [])
    early = result.early
    assert early["method"] == "early read" and early["basis"] == "early" and len(early["forecast"]) == 8
    assert early["forecast"][0]["units"] == pytest.approx(50, abs=1) and early["forecast"][0]["low"] < 50 < early["forecast"][0]["high"]
    assert result.restock is None  # an early read never feeds a restock quantity


async def test_two_weeks_is_too_few_for_even_an_early_read_and_a_ready_product_has_none(world):
    org = await world.org()
    young = await world.product(org, name="Young", weeks=2)
    ready = await world.product(org, name="Ready", weeks=30)
    assert (await call(org, api.get_product_forecast, young, current_user=user(org))).early is None
    full = await call(org, api.get_product_forecast, ready, current_user=user(org))
    assert full.state == "ready" and full.early is None and full.lookalikes == []


async def test_the_monday_job_saves_the_early_read_and_it_is_scored_like_any_forecast(world, admin_conn):
    org = await world.org()
    pid = await world.product(org, weeks=8, weekly=50)
    result = await snapshot_job.snapshot_forecasts()
    assert result["early_reads_saved"] >= 1
    rows = await admin_conn.fetch("SELECT step, basis, method, engine_version, naive_units FROM product_forecasts WHERE product_id = $1 ORDER BY step", pid)
    assert [r["step"] for r in rows] == list(range(1, 9)) and {r["basis"] for r in rows} == {"early"}
    assert {r["method"] for r in rows} == {"early read"} and {r["engine_version"] for r in rows} == {ENGINE_VERSION}
    await admin_conn.execute("UPDATE product_forecasts SET made_on = made_on - 28, week_start = week_start - 28 WHERE product_id = $1", pid)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        scored = await score_due_outcomes(db, org, NEXT_MONDAY)
        await db.commit()
    assert scored["forecast_weeks_scored"] == 4
    assert {r["basis"] for r in await admin_conn.fetch("SELECT basis FROM forecast_week_outcomes WHERE product_id = $1", pid)} == {"early"}


# --- look-alikes --------------------------------------------------------------------------------------------------


async def test_a_new_product_is_shown_beside_the_clients_similar_products_and_never_another_clients(world):
    org, other = await world.org(), await world.org()
    new = await world.product(org, name="New cricket glove", weeks=6, weekly=20, category="Sports")
    await world.product(org, name="Cricket bat", weeks=30, weekly=80, category="Sports", price=65)
    await world.product(org, name="Blender", weeks=30, weekly=200, category="Kitchen")
    await world.product(org, name="Young sports item", weeks=6, weekly=40, category="Sports")  # alike but not itself forecastable
    await world.product(other, name="Someone else's bat", weeks=30, weekly=999, category="Sports")
    result = await call(org, api.get_product_forecast, new, current_user=user(org))
    assert [(a["name"], a["weekly"]) for a in result.lookalikes] == [("Cricket bat", pytest.approx(80, abs=4))]
    assert result.lookalikes[0]["similarity"] > 0.6 and result.lookalikes[0]["weeks_of_history"] == 30


# --- suggested stockouts ------------------------------------------------------------------------------------------


async def test_a_two_week_gap_is_suggested_and_disappears_once_confirmed(world):
    org = await world.org()
    pid = await world.product(org, weekly=70, weeks=30, gaps=[(100, 14)])  # 10 a day, then nothing for 14 days
    start = THIS_MONDAY - timedelta(weeks=30)
    result = await call(org, api.get_product_forecast, pid, current_user=user(org))
    assert len(result.stockout_suggestions) == 1
    s = result.stockout_suggestions[0]
    assert (s["start_date"], s["end_date"], s["days"], s["normal_per_week"]) == ((start + timedelta(days=100)).isoformat(), (start + timedelta(days=113)).isoformat(), 14, 70)

    await call(org, api.add_stockout, pid, api.StockoutIn(start_date=date.fromisoformat(s["start_date"]), end_date=date.fromisoformat(s["end_date"]), note="confirmed"), current_user=user(org))
    again = await call(org, api.get_product_forecast, pid, current_user=user(org))
    assert again.stockout_suggestions == [] and len(again.stockouts) == 1  # confirmed: now an entered stockout the forecast uses
    assert again.quality["stockout_weeks_adjusted"] >= 2


async def test_dismissing_a_suggestion_keeps_it_from_coming_back_and_can_be_repeated(world):
    org = await world.org()
    pid = await world.product(org, weekly=70, weeks=30, gaps=[(100, 14)])
    first = (await call(org, api.get_product_forecast, pid, current_user=user(org))).stockout_suggestions[0]
    body = api.StockoutDismissIn(start_date=date.fromisoformat(first["start_date"]), end_date=date.fromisoformat(first["end_date"]))
    await call(org, api.dismiss_stockout_suggestion, pid, body, current_user=user(org))
    await call(org, api.dismiss_stockout_suggestion, pid, body, current_user=user(org))  # twice is fine
    result = await call(org, api.get_product_forecast, pid, current_user=user(org))
    assert result.stockout_suggestions == [] and result.stockouts == []  # not suggested, and not entered either


async def test_a_nonsense_dismissal_is_refused(world):
    org = await world.org()
    pid = await world.product(org, weeks=4)
    with pytest.raises(Exception) as err:
        await call(org, api.dismiss_stockout_suggestion, pid, api.StockoutDismissIn(start_date=TODAY, end_date=TODAY - timedelta(days=3)), current_user=user(org))
    assert getattr(err.value, "status_code", None) == 422


async def test_a_viewer_can_see_suggestions_but_not_confirm_or_dismiss_them(world, admin_conn, asgi_app):
    org = await world.org()
    pid = await world.product(org, weekly=70, weeks=30, gaps=[(100, 14)])
    viewer = issue_app_token((await world.real_user(org, "viewer")).user_id, org, "viewer")
    manager = issue_app_token((await world.real_user(org, "client_manager")).user_id, org, "client_manager")
    start = (THIS_MONDAY - timedelta(weeks=30) + timedelta(days=100)).isoformat()
    body = {"start_date": start, "end_date": (THIS_MONDAY - timedelta(weeks=30) + timedelta(days=113)).isoformat()}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        h = lambda tok: {"Authorization": f"Bearer {tok}"}  # noqa: E731
        seen = await client.get(f"/products/{pid}/forecast", headers=h(viewer))
        assert seen.status_code == 200 and len(seen.json()["stockout_suggestions"]) == 1
        assert (await client.post(f"/products/{pid}/stockout-suggestions/dismiss", json=body, headers=h(viewer))).status_code == 403
        assert (await client.post(f"/products/{pid}/stockout-suggestions/dismiss", json=body, headers=h(manager))).status_code == 201
