"""What to buy with a set amount (app/budget_plan.py): the Buy List spent down in priority order, cut to MOQ multiples,
never counting an unknown cost as free. The last test runs the endpoint against the database."""

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.auth.dependencies import CurrentUser
from app.budget_plan import affordable_qty, fit_to_budget
from app.db import fresh_worker_session, set_tenant
from app.routers import forecasting as buy_api
from app.tasks.purchase_recommendation import _compute_org


def item(name, qty, cost, moq=1):
    return {"product_name": name, "order_qty": qty, "unit_cost": cost, "moq": moq}


@pytest.mark.parametrize("qty,cost,moq,left,fits", [
    (100, 250, 1, 25_000, 100),  # exactly fits
    (100, 250, 1, 24_999, 99),
    (100, 250, 10, 24_999, 90),  # cut to a multiple of the MOQ
    (100, 250, 10, 2_499, 0),  # not even one MOQ
    (100, 0, 10, 0, 100),  # free stock always fits
])
def test_a_line_is_bought_whole_or_cut_to_a_multiple_of_its_moq(qty, cost, moq, left, fits):
    assert affordable_qty(qty, cost, moq, left) == fits


def test_bad_inputs_fail_loudly():
    with pytest.raises(ValueError):
        affordable_qty(10, 100, 0, 1_000)
    with pytest.raises(ValueError):
        fit_to_budget([], 0)


def test_the_budget_goes_to_the_most_urgent_lines_first_and_the_rest_waits():
    items = [item("urgent", 400, 1000.0, moq=50), item("unpriced", 10, None), item("next", 100, 500.0), item("cheap", 20, 10.0),
             item("nothing to order", 0, 5.0)]
    plan = fit_to_budget(items, 300_000)
    assert [(b["product_name"], b["budget_qty"], b["budget_value"], b["cut"]) for b in plan["bought"]] == [
        ("urgent", 300, 300_000.0, True),  # 400 x ₹1,000 does not fit: cut to 300 (a multiple of 50)
    ]
    assert [d["product_name"] for d in plan["deferred"]] == ["next", "cheap"]
    assert [u["product_name"] for u in plan["unpriced"]] == ["unpriced"]  # never counted as free
    assert plan["totals"] == {"budget": 300_000, "spent": 300_000.0, "left": 0.0, "deferred_value": 100_000 + 50_000 + 200}


def test_what_is_left_after_a_cut_line_still_buys_cheaper_lines():
    plan = fit_to_budget([item("bulk", 100, 70.0, moq=10), item("small", 5, 20.0)], 1_000)
    assert [(b["product_name"], b["budget_qty"]) for b in plan["bought"]] == [("bulk", 10), ("small", 5)]  # 700 then 100
    assert plan["totals"]["left"] == 200.0


def test_cents_never_round_a_plan_over_the_budget():
    plan = fit_to_budget([item("a", 3, 0.1), item("b", 1, 0.7)], 1.0)
    assert plan["totals"]["spent"] <= 1.0 and plan["totals"]["spent"] == 1.0


async def test_the_endpoint_plans_the_clients_own_buy_list_in_its_currency(admin_conn, make_org):
    org, other = await make_org(), await make_org()
    await admin_conn.execute("UPDATE organizations SET currency = 'INR' WHERE id = $1", org)

    async def product(org_id, unit_cost):
        pid = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Slide Sandal', $2, 'manual', 'active') RETURNING id",
            org_id, f"SKU-{uuid.uuid4().hex[:6]}")
        await admin_conn.execute(  # 8 weeks x 50 + 100 safety - 40 on hand = 460 to order, in tens
            "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq, "
            "unit_cost, stock_source, stock_as_of) VALUES ($1, $2, 40, 50, 28, 14, 10, $3, 'csv', $4)",
            pid, org_id, unit_cost, datetime.now(timezone.utc) - timedelta(days=1))
        return str(pid)

    priced, unpriced = await product(org, 100), await product(org, None)
    await product(other, 1)  # another client's line never appears
    params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE active = true"))
    for org_id in (org, other):
        await _compute_org(str(org_id), "test", params, None)
    user_id = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = 'viewer'), $2) RETURNING id",
        org, f"{uuid.uuid4().hex[:8]}@test.invalid")
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        plan = await buy_api.get_budget_plan(amount=30_000, current_user=CurrentUser(user_id=user_id, organization_id=org, role="viewer"), db=db)
    assert plan.currency == "INR"
    assert [(b["product_id"], b["order_qty"], b["budget_qty"], b["cut"]) for b in plan.bought] == [(priced, 460, 300, True)]
    assert [u["product_id"] for u in plan.unpriced] == [unpriced] and plan.deferred == []
    assert plan.totals == {"budget": 30_000, "spent": 30_000.0, "left": 0.0, "deferred_value": 16_000.0}
