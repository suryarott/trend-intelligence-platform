"""Restock quantity: the original maths, and the lead-time-aware version (rule v3.1)."""

from types import SimpleNamespace

from app.tasks.purchase_recommendation import _compute_recommendation


def _inv(**kw):
    base = dict(current_stock=200, avg_weekly_sell_through=50, lead_time_days=28, safety_stock_days=14, moq=100)
    return SimpleNamespace(**{**base, **kw})


def _qty(inv, lead_time_aware):
    return _compute_recommendation(inv, 1.0, 8, 1.15, lead_time_aware=lead_time_aware)


def test_original_maths_ignores_lead_time():
    # 8 weeks x 50 + 14 days safety (100) - 200 stock = 300
    assert _qty(_inv(lead_time_days=7), False)["recommended_qty"] == _qty(_inv(lead_time_days=90), False)["recommended_qty"] == 300


def test_lead_time_aware_covers_what_sells_before_the_order_arrives():
    # (8 + 4 weeks) x 50 + 100 safety - 200 stock = 500, a full 4 weeks (200 units) more than before
    rec = _qty(_inv(), True)
    assert rec["projected_demand_units"] == 600 and rec["recommended_qty"] == 500
    # longer lead time -> bigger order; zero lead time -> same as the original
    assert _qty(_inv(lead_time_days=56), True)["recommended_qty"] == 700
    assert _qty(_inv(lead_time_days=0), True)["recommended_qty"] == 300


def test_lead_time_aware_still_rounds_up_to_moq_and_never_goes_negative():
    assert _qty(_inv(lead_time_days=29), True)["recommended_qty"] % 100 == 0
    assert _qty(_inv(current_stock=5000), True)["recommended_qty"] == 0
