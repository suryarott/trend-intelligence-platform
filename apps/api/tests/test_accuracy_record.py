"""The accuracy record (improvement plan item 3): counts always, shares only once there are 8 scored weeks and 30 judged orders;
orders whose product ran out are left out of the share; pooled across clients for admin with no names; and the client's own line
in the Monday email only once it is ready."""

import uuid
from datetime import date, datetime, timedelta, timezone

from app.outcomes import RECORD_MIN_JUDGED, RECORD_MIN_WEEKS, accuracy_record
from app.tasks import reports

MONDAY = date(2026, 8, 3)


def recs(weeks, per_week, verdicts=("right_sized", "right_sized", "too_little", "too_much", "unclear"), org="o1"):
    return [{"verdict": verdicts[i % len(verdicts)], "window_start": MONDAY + timedelta(weeks=w), "organization_id": org}
            for w in range(weeks) for i in range(per_week)]


def test_below_the_minimums_the_counts_show_and_the_shares_do_not():
    early = accuracy_record([], recs(RECORD_MIN_WEEKS - 1, 10))
    assert early["ready"] is False and early["weeks"] == 7 and early["pct_right"] is None and early["improvement_pct"] is None
    assert early["right_sized"] == 28 and early["judged"] == 56  # 70 orders, 14 ran out
    few = accuracy_record([], recs(RECORD_MIN_WEEKS, 3))  # 8 weeks but only 24 orders, all judged
    assert few["judged"] < RECORD_MIN_JUDGED and few["ready"] is False


def test_once_ready_the_share_leaves_out_orders_whose_product_ran_out():
    record = accuracy_record([], recs(8, 5) + recs(8, 5, org="o2"))
    assert record["ready"] and record["clients"] == 2 and record["judged"] == 64
    assert record["pct_right"] == 0.5  # 32 right of 64 judged, the 16 that ran out are not counted either way
    assert record["tolerance_pct"] == 20


def test_the_forecast_part_compares_with_a_plain_four_week_average():
    rows = [{"product_id": "p", "week_start": MONDAY, "weeks_ahead": 1, "method": "ses", "forecast": 90.0, "actual": 100.0, "abs_error": 10.0,
             "naive_abs_error": 20.0, "in_range": True}]
    record = accuracy_record(rows, recs(8, 5))
    assert (record["forecast_wmape"], record["naive_wmape"], record["improvement_pct"]) == (0.1, 0.2, 50)


def test_the_email_line_says_how_many_were_about_right_and_shows_only_when_ready():
    record = accuracy_record([], recs(8, 5))
    start = datetime(2026, 10, 14, tzinfo=timezone.utc)
    out = reports._render_html(start, start, [], orders=[{"product_name": "Bat", "order_qty": 3, "urgency": "now", "order_by": "2026-10-14",
                                                          "why": "x", "supplier": None}], record=record)
    assert "16 of the 32 restock quantities we suggested were about right (within 20% of what you needed)" in out
    assert "about right" not in reports._render_html(start, start, [], orders=[], record=None)


async def test_the_admin_record_pools_every_client_and_names_none(admin_conn, make_org):
    from app.auth.dependencies import CurrentUser
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from app.config import settings
    from app.routers import admin_pilot_metrics as api

    orgs = [await make_org(), await make_org()]
    pid = {}
    for org in orgs:
        pid[org] = await admin_conn.fetchval(
            "INSERT INTO products (organization_id, name, source, status) VALUES ($1, $2, 'manual', 'active') RETURNING id", org, f"P {uuid.uuid4().hex[:4]}")
    today = date.today()
    for org in orgs:
        for w in range(2):
            snap = await admin_conn.fetchval(
                "INSERT INTO purchase_recommendation_snapshots (organization_id, product_id, snapshot_date, recommended_qty, risk_level, trend_driven, "
                "rate_source, horizon_days, stock_at_decision, safety_stock_units, demand_uplift_multiplier, moq, scoring_rules_version) "
                "VALUES ($1, $2, $3, 10, 'OK', false, 'sales', 70, 5, 2, 1.0, 1, 'v3') RETURNING id",
                org, pid[org], today - timedelta(weeks=12 + 11 * w))  # 11 weeks apart: two separate decisions, not one repeated
            await admin_conn.execute(
                "INSERT INTO purchase_recommendation_outcomes (organization_id, product_id, snapshot_id, window_start, window_end, units_sold, needed_units, "
                "recommended_qty, verdict, scored_on) VALUES ($1, $2, $3, $4, $5, 9, 10, 10, 'right_sized', $6)",
                org, pid[org], snap, today - timedelta(weeks=12 + 11 * w), today - timedelta(weeks=2 + 11 * w), today)
    engine = create_async_engine(settings.database_url_platform_admin)  # its own pool: the app's shared one is bound to another loop
    try:
        async with AsyncSession(engine) as db:
            out = await api.get_accuracy_record(current_user=CurrentUser(user_id=uuid.uuid4(), organization_id=uuid.uuid4(), role="platform_admin"), admin_db=db)
    finally:
        await engine.dispose()
    assert out.clients >= 2 and out.right_sized >= 4  # pooled across clients (other tests' rows may add to it)
    assert not out.ready or out.pct_right is not None
    assert "organization" not in out.model_dump() and "name" not in str(out.model_dump().keys())
