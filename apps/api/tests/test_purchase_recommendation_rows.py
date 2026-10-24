"""The restock job against the database: which recommendation rows a product keeps, and the uplift on a rate from sales.

Until 2026-10-24 the job only inserted and updated rows, never deleted them, and the buy list takes a product's biggest
ask. So a row for a trend that had since been retired or unmapped, or a routine row worked out from an older stock
figure, kept asking for its old quantity forever. And a rate taken from sales that a trend had already lifted was
multiplied by that trend's full uplift again (rule flag net_of_sales_lift, v3.1)."""

import json
import uuid
from datetime import date, timedelta

import pytest

from app.db import fresh_worker_session, set_tenant
from app.product_forecasts import forecast_product, load_inputs
from app.tasks.purchase_recommendation import _compute_org, _lift_already_in_sales, _net_of_lift

THIS_MONDAY = date.today() - timedelta(days=date.today().weekday())


@pytest.fixture
async def world(admin_conn, make_org, make_trend):
    async def product(org_id, stock=100, rate=50):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")
        await admin_conn.execute(
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq) "
            "VALUES ($1, $2, $3, $4, 14, 14, 10)", pid, org_id, stock, rate)
        return pid

    async def trend(org_id, pid, opportunity=85.0):
        """A trend mapped to the product (full match) and scored for the organization: band 80+ is a 1.6 uplift under v3."""
        tid = await make_trend()
        await admin_conn.execute(
            "INSERT INTO trend_product_mapping (trend_id, product_id, organization_id, match_score, semantic_sim, attribute_overlap, category_match) "
            "VALUES ($1, $2, $3, 1.0, 1.0, 0, 1)", tid, pid, org_id)
        if opportunity is not None:
            await admin_conn.execute(
                "INSERT INTO trend_relevance_scores (trend_id, organization_id, trend_strength, client_relevance, opportunity, scoring_rules_version) "
                "VALUES ($1, $2, 70, 70, $3, 'v3')", tid, org_id, opportunity)
        return tid

    async def sales(org_id, pid, weekly_by_week):
        """Daily sales for the weeks given (oldest first) that end last Sunday."""
        start = THIS_MONDAY - timedelta(weeks=len(weekly_by_week))
        for w, weekly in enumerate(weekly_by_week):
            for d in range(7):
                await admin_conn.execute(
                    "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                    org_id, pid, start + timedelta(weeks=w, days=d), weekly // 7 + (1 if d < weekly % 7 else 0), f"{pid}:{w}:{d}")

    async def run(org_id, **flags):
        params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE active = true"))
        params["purchase_recommendation"].update(flags)
        return await _compute_org(str(org_id), "test", params, None)

    async def rows(org_id):
        """{trend_id or None: (recommended_qty, multiplier)} for every row the organization has."""
        return {
            r["trend_id"]: (r["recommended_qty"], float(r["demand_uplift_multiplier"]))
            for r in await admin_conn.fetch("SELECT trend_id, recommended_qty, demand_uplift_multiplier FROM purchase_recommendations WHERE organization_id = $1", org_id)
        }

    yield type("W", (), {k: staticmethod(v) for k, v in dict(org=make_org, product=product, trend=trend, sales=sales, run=run, rows=rows).items()})


# --- stale rows ---------------------------------------------------------------------------------------------------


async def test_a_trend_unmapped_from_the_product_leaves_no_row_behind(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    tid = await world.trend(org, pid)
    await world.run(org)
    assert set(await world.rows(org)) == {tid}  # the trend row only: no routine row beside it
    await admin_conn.execute("DELETE FROM trend_product_mapping WHERE trend_id = $1", tid)
    result = await world.run(org)
    assert await world.rows(org) == {None: (400, 1.0)}  # 8 weeks x 50 + 14 days' safety (100) - 100 stock
    assert result["stale_recommendations_removed"] == 1


async def test_a_retired_trend_still_mapped_gives_way_to_a_routine_row(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    tid = await world.trend(org, pid)
    await world.run(org)
    boosted = (await world.rows(org))[tid]
    await admin_conn.execute("UPDATE trends SET status = 'merged' WHERE id = $1", tid)  # how every cleanup retires a trend
    await world.run(org)
    after = await world.rows(org)
    assert set(after) == {None} and after[None][0] < boosted[0] and after[None][1] == 1.0


async def test_the_routine_row_goes_once_a_trend_takes_over(world):
    org = await world.org()
    pid = await world.product(org)
    await world.run(org)
    assert set(await world.rows(org)) == {None}
    tid = await world.trend(org, pid)
    await world.run(org)
    assert set(await world.rows(org)) == {tid}


async def test_a_product_whose_stock_figure_is_cleared_loses_its_rows(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    await world.run(org)
    await admin_conn.execute("UPDATE product_inventory SET current_stock = NULL WHERE product_id = $1", pid)
    result = await world.run(org)
    assert await world.rows(org) == {} and result["skipped_incomplete_inventory"] == 1


async def test_a_mapping_not_scored_yet_keeps_its_last_row_until_the_next_run(world, admin_conn):
    org = await world.org()
    pid = await world.product(org)
    tid = await world.trend(org, pid)
    await world.run(org)
    before = (await world.rows(org))[tid]
    await admin_conn.execute("DELETE FROM trend_relevance_scores WHERE trend_id = $1", tid)  # e.g. rescoring has not reached it yet
    await world.run(org)
    after = await world.rows(org)
    assert after[tid] == before and None in after  # the old trend row stands; a routine row covers the product meanwhile


async def test_the_buy_list_shows_the_quantity_of_the_rows_that_remain(world, admin_conn):
    from app.routers.forecasting import buy_list_for_client

    org = await world.org()
    pid = await world.product(org)
    tid = await world.trend(org, pid)
    await world.run(org)
    await admin_conn.execute("UPDATE trends SET status = 'merged' WHERE id = $1", tid)
    await world.run(org)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        item = (await buy_list_for_client(db, include_all=True))[0]
    assert (item["recommended_qty"], item["trend_multiplier"], item["trend_driven"]) == ((await world.rows(org))[None][0], 1.0, False)


async def test_one_clients_run_never_deletes_another_clients_rows(world):
    org_a, org_b = await world.org(), await world.org()
    await world.product(org_a)
    await world.product(org_b)
    await world.run(org_b)
    await world.run(org_a)
    assert set(await world.rows(org_b)) == {None}


# --- the uplift on a rate from sales --------------------------------------------------------------------------------


async def _sales_rate_product(world, org, weekly_by_week):
    pid = await world.product(org, rate=None)  # nothing typed: the rate comes from sales
    await world.sales(org, pid, weekly_by_week)
    tid = await world.trend(org, pid)
    return pid, tid


async def _expected_lift(org, pid):
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        rows, stockouts = await load_inputs(db, [pid])
        return _lift_already_in_sales(forecast_product(rows, stockouts, pid))


async def test_a_lift_already_in_the_sales_rate_is_not_multiplied_again_under_the_flag(world):
    org = await world.org()
    pid, tid = await _sales_rate_product(world, org, [42] * 26 + [84] * 4)  # sales doubled over the last four weeks
    await world.run(org)
    assert (await world.rows(org))[tid][1] == pytest.approx(1.6)  # v3: the full uplift on top of the lifted rate
    await world.run(org, net_of_sales_lift=True)
    lift = await _expected_lift(org, pid)
    assert lift > 1.5
    assert (await world.rows(org))[tid][1] == pytest.approx(_net_of_lift(1.6, lift), abs=1e-6) and (await world.rows(org))[tid][1] < 1.6


async def test_flat_sales_keep_the_whole_uplift_under_the_flag(world):
    org = await world.org()
    _, tid = await _sales_rate_product(world, org, [80] * 30)
    await world.run(org, net_of_sales_lift=True)
    assert (await world.rows(org))[tid][1] == pytest.approx(1.6)


async def test_a_typed_rate_keeps_the_whole_uplift_under_the_flag(world):
    org = await world.org()
    pid = await world.product(org, rate=50)
    await world.sales(org, pid, [42] * 26 + [84] * 4)  # sales exist, but v3 without prefer_sales_rate uses the typed 50
    tid = await world.trend(org, pid)
    await world.run(org, net_of_sales_lift=True)
    assert (await world.rows(org))[tid][1] == pytest.approx(1.6)
