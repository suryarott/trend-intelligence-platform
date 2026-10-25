"""Did the trend uplift come true? For scored recommendations, the lift we predicted (the uplift multiplier) against the lift
sales really showed over the rate the quantity was worked out from, trend-driven orders beside routine ones as a yardstick.
From the 2026-10-23 review: the platform's core claim was never checked."""

import uuid
from datetime import date, timedelta

from app.auth.dependencies import CurrentUser
from app.db import fresh_worker_session, set_tenant
from app.outcomes import recommendation_scorecard, uplift_check
from app.routers import forecasting as api

TODAY = date.today()


def _row(product, start_week, driven, multiplier, rate, sold, days=70, verdict="right_sized"):
    start = date(2026, 1, 5) + timedelta(weeks=start_week)
    return {"verdict": verdict, "recommended_qty": 1, "needed_units": 1, "rate_source": "sales", "trend_driven": driven, "organization_id": "o",
            "product_id": product, "window_start": start, "window_end": start + timedelta(days=days), "stock_as_of": None,
            "units_sold": sold, "weekly_rate": rate, "multiplier": multiplier}


def test_the_predicted_and_the_real_lift_are_pooled_by_units():
    rows = [
        _row("a", 0, True, 1.4, 50, 600),  # 10 weeks: 60 a week against 50, +20%
        _row("b", 0, True, 1.2, 150, 1650),  # 165 a week against 150, +10%
        _row("c", 0, False, 1.0, 100, 950),  # routine: 95 against 100, -5%
    ]
    driven, routine = uplift_check(rows)
    assert driven == {"trend_driven": True, "orders": 2, "predicted_lift_pct": 30.0, "actual_lift_pct": 12.5}  # (60 + 165) / (50 + 150)
    assert routine == {"trend_driven": False, "orders": 1, "predicted_lift_pct": 0.0, "actual_lift_pct": -5.0}


def test_stockouts_repeats_and_rows_without_a_rate_are_left_out():
    rows = [
        _row("a", 0, True, 1.4, 50, 600),
        _row("a", 1, True, 1.4, 50, 9999),  # the same decision again a week later: a repeat
        _row("b", 0, True, 1.4, 50, 10, verdict="unclear"),  # it ran out: sales understate demand
        _row("c", 0, True, 1.4, None, 600),  # no rate recorded
    ]
    driven, routine = uplift_check(rows)
    assert (driven["orders"], driven["actual_lift_pct"]) == (1, 20.0)
    assert routine == {"trend_driven": False, "orders": 0, "predicted_lift_pct": None, "actual_lift_pct": None}


def test_the_scorecard_carries_it():
    card = recommendation_scorecard([_row("a", 0, True, 1.4, 50, 600)])
    assert card["uplift_check"][0]["actual_lift_pct"] == 20.0


async def test_the_clients_scorecard_reads_it_from_the_ledger(admin_conn, make_org):
    org = await make_org()
    pid = await admin_conn.fetchval("INSERT INTO products (organization_id, name, source, status) VALUES ($1, 'Bat', 'manual', 'active') RETURNING id", org)
    start = TODAY - timedelta(weeks=20)
    snap = await admin_conn.fetchval(
        "INSERT INTO purchase_recommendation_snapshots (organization_id, product_id, snapshot_date, recommended_qty, risk_level, trend_driven, rate_source, "
        "horizon_days, stock_at_decision, safety_stock_units, demand_uplift_multiplier, weekly_rate, moq, scoring_rules_version) "
        "VALUES ($1, $2, $3, 500, 'OK', true, 'sales', 70, 100, 50, 1.3, 50, 1, 'v3.1') RETURNING id", org, pid, start)
    await admin_conn.execute(
        "INSERT INTO purchase_recommendation_outcomes (organization_id, product_id, snapshot_id, window_start, window_end, units_sold, needed_units, "
        "recommended_qty, verdict, scored_on) VALUES ($1, $2, $3, $4, $5, 650, 600, 500, 'right_sized', $6)",
        org, pid, snap, start, start + timedelta(days=70), TODAY)
    async with fresh_worker_session() as db:
        await set_tenant(db, org)
        card = await api.get_scorecard(current_user=CurrentUser(user_id=uuid.uuid4(), organization_id=org, role="client_admin"), db=db)
    driven = card.recommendations["uplift_check"][0]
    assert driven == {"trend_driven": True, "orders": 1, "predicted_lift_pct": 30.0, "actual_lift_pct": 30.0}  # 65 a week against 50
