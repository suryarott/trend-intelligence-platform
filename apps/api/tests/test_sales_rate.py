"""The restock quantity uses what the client really sells. Until 2026-10-05 the weekly sales rate it multiplies was only
ever the number typed into the catalogue sheet, however much sales history had been uploaded (see
docs/ARTICLE_GAP_ANALYSIS.md). Now: with no typed rate the rate comes from their orders; with both, a rule version that
carries prefer_sales_rate (v3.1) uses the orders; v3 keeps the typed number."""

import uuid
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.tasks.purchase_recommendation import _choose_rate, _compute_recommendation


def inv(**kw):
    base = dict(current_stock=200, avg_weekly_sell_through=50, lead_time_days=28, safety_stock_days=14, moq=100)
    return SimpleNamespace(**{**base, **kw})


def ready(baseline):
    return {"state": "ready", "baseline_weekly": baseline}


NOT_READY = {"state": "insufficient", "weeks_of_history": 5, "weeks_needed": 7}


@pytest.mark.parametrize("typed,forecast,prefer,expected", [
    (50, ready(80), False, (50.0, "typed")),  # v3: the typed number stays
    (50, ready(80), True, (80.0, "sales")),  # v3.1: what they really sell
    (None, ready(80), False, (80.0, "sales")),  # nothing typed: sales fill the gap whatever the rule version
    (50, {"state": "stale", "data_through": "2025-08-03"}, True, (50.0, "typed")),  # sales data that ended long ago
    (None, NOT_READY, True, (None, None)),  # nothing to go on
    (50, NOT_READY, True, (50.0, "typed")),  # too little sales history: the typed number
    (50, None, True, (50.0, "typed")),  # no sales at all
    (None, None, False, (None, None)),
    (0, ready(0), True, (0.0, "sales")),  # a product that really sells nothing is a zero, not 'missing'
])
def test_which_rate_is_used(typed, forecast, prefer, expected):
    assert _choose_rate(typed, forecast, prefer) == expected


def test_the_sales_rate_drives_the_quantity_and_is_recorded():
    typed = _compute_recommendation(inv(), 1.0, 8, 1.15)
    from_sales = _compute_recommendation(inv(), 1.0, 8, 1.15, weekly_rate=80.0, rate_source="sales")
    # 8 weeks x 80 + 14 days safety (160) - 200 stock = 600, against 300 from the typed 50 a week
    assert typed["recommended_qty"] == 300 and typed["rate_source"] == "typed" and typed["weekly_rate"] == 50.0
    assert from_sales["recommended_qty"] == 600 and from_sales["rate_source"] == "sales" and from_sales["weekly_rate"] == 80.0
    assert from_sales["safety_stock_units"] == 160  # safety stock follows the real rate too


def test_a_rate_of_zero_gives_no_order_and_no_division_by_zero():
    rec = _compute_recommendation(inv(current_stock=0), 1.0, 8, 1.15, weekly_rate=0.0, rate_source="sales")
    assert rec["recommended_qty"] == 0 and rec["risk_level"] == "OK"


# --- the real job, against the database ---------------------------------------------------------------------


# 30 weeks of sales that ended a couple of weeks ago (a forecast ignores sales data that has gone stale)
MONDAY = date.today() - timedelta(days=date.today().weekday()) - timedelta(weeks=32)


async def _world(admin_conn, make_org, typed_rate):
    """An organization with one product, its inventory, and 30 weeks of sales at 80 units a week."""
    org_id = await make_org()
    product_id = await admin_conn.fetchval(
        "INSERT INTO products (organization_id, name, sku, source, status) VALUES ($1, 'Kashmir Willow Cricket Bat', $2, 'manual', 'active') RETURNING id",
        org_id, f"SKU-{uuid.uuid4().hex[:6]}")
    await admin_conn.execute(
        "INSERT INTO product_inventory (product_id, organization_id, current_stock, avg_weekly_sell_through, lead_time_days, safety_stock_days, moq) VALUES ($1, $2, 200, $3, 28, 14, 100)",
        product_id, org_id, typed_rate)
    for w in range(30):
        for d in range(7):
            units = 80 // 7 + (1 if d < 80 % 7 else 0)
            await admin_conn.execute(
                "INSERT INTO sales_history (organization_id, product_id, sku, sale_date, units_sold, source, external_id) VALUES ($1, $2, 'S', $3, $4, 'csv_upload', $5)",
                org_id, product_id, MONDAY + timedelta(weeks=w, days=d), units, f"{org_id}:{product_id}:{w}:{d}")
    return org_id, product_id


async def _run(admin_conn, org_id, prefer):
    import json

    from app.tasks.purchase_recommendation import _compute_org

    params = json.loads(await admin_conn.fetchval("SELECT params_json::text FROM scoring_rules WHERE active = true"))
    params["purchase_recommendation"]["prefer_sales_rate"] = prefer
    await _compute_org(str(org_id), "test", params, None)
    return await admin_conn.fetchrow("SELECT rate_source, weekly_rate, recommended_qty FROM purchase_recommendations WHERE organization_id = $1", org_id)


async def test_a_product_with_sales_but_no_typed_rate_now_gets_a_recommendation(admin_conn, make_org):
    org_id, _ = await _world(admin_conn, make_org, None)  # before: skipped entirely ("missing sell-through")
    rec = await _run(admin_conn, org_id, False)
    assert rec is not None and rec["rate_source"] == "sales" and float(rec["weekly_rate"]) == pytest.approx(80, abs=3)


async def test_the_typed_rate_stays_under_a_rule_without_the_flag_and_sales_win_under_v3_1(admin_conn, make_org):
    org_id, _ = await _world(admin_conn, make_org, 50)
    old = await _run(admin_conn, org_id, False)
    assert (old["rate_source"], float(old["weekly_rate"])) == ("typed", 50.0)
    new = await _run(admin_conn, org_id, True)
    assert new["rate_source"] == "sales" and float(new["weekly_rate"]) == pytest.approx(80, abs=3)
    assert new["recommended_qty"] > old["recommended_qty"]  # they really sell more than they typed


async def test_too_little_sales_history_keeps_the_typed_rate_even_when_the_rule_prefers_sales(admin_conn, make_org):
    org_id, product_id = await _world(admin_conn, make_org, 50)
    await admin_conn.execute("DELETE FROM sales_history WHERE product_id = $1 AND sale_date >= $2", product_id, MONDAY + timedelta(weeks=6))  # 6 weeks left
    rec = await _run(admin_conn, org_id, True)
    assert (rec["rate_source"], float(rec["weekly_rate"])) == ("typed", 50.0)
