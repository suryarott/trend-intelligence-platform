"""The client's results, month by month: stockouts avoided and dead stock reduced (app/results.py has the rules).

  GET /results/monthly    the last RESULTS_MONTHS months, newest first, for any signed-in user of the organization

Read-only. Tenant-scoped by row-level security: get_current_user sets the caller's organization on the session, so every
query here sees only that organization's warnings, sales and orders."""

from __future__ import annotations

import uuid
from datetime import date, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.models import DemandEvent, InventorySnapshot, PurchaseOrder
from app.product_forecasts import load_inputs, sales_coverage, today_utc
from app.results import RESULT_KINDS, classify, monthly_results, ordered_within, warning_window_end
from app.routers.forecasting import org_currency
from app.warning_outcomes import judge

router = APIRouter(prefix="/results", tags=["results"])

RESULTS_MONTHS = 6  # this month and the five before it


class MonthlyResult(BaseModel):
    month: str  # YYYY-MM, the month the warnings were raised in
    stockout_warnings: int
    stockout_warnings_judged: int
    stockouts_avoided: int
    ran_out: int
    overstock_warnings: int
    overstock_warnings_judged: int
    dead_stock_reduced: int
    dead_stock_value: float | None  # at cost, in `currency`; None while none of them had a unit cost
    dead_stock_unvalued: int


class MonthlyResultsResponse(BaseModel):
    currency: str
    months: list[MonthlyResult]


def first_month_start(today: date, months: int) -> date:
    """The first day of the month `months - 1` months before `today`'s."""
    if months < 1:
        raise ValueError(f"months must be at least 1, got {months}")
    index = today.year * 12 + today.month - 1 - (months - 1)
    return date(index // 12, index % 12 + 1, 1)


async def _daily_units(db: AsyncSession, product_ids: list[uuid.UUID]) -> tuple[dict, dict]:
    """({product_id: {day: net units sold}}, {product_id: [(start, end)]} entered stockouts)."""
    rows, stockouts = await load_inputs(db, product_ids)
    daily = {pid: {r["sale_date"]: r["units_sold"] - r["returned_units"] for r in rs} for pid, rs in rows.items()}
    return daily, stockouts


async def _out_of_stock_days(db: AsyncSession, product_ids: list[uuid.UUID], stockouts: dict, today: date) -> dict[uuid.UUID, set[date]]:
    """Every day each product was out of stock: inside an entered stockout period, or a stock count of zero or less."""
    out: dict[uuid.UUID, set[date]] = {}
    for pid, periods in stockouts.items():
        for start, end in periods:
            out.setdefault(pid, set()).update(start + timedelta(days=i) for i in range(((end or today) - start).days + 1))
    for pid, as_of in (await db.execute(
        select(InventorySnapshot.product_id, InventorySnapshot.as_of)
        .where(InventorySnapshot.product_id.in_(product_ids), InventorySnapshot.on_hand <= 0)
    )).all():
        out.setdefault(pid, set()).add(as_of.astimezone(timezone.utc).date())
    return out


async def _order_dates(db: AsyncSession, product_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[date]]:
    """The days each product's orders were placed, cancelled orders left out."""
    out: dict[uuid.UUID, list[date]] = {}
    for pid, placed_on in (await db.execute(
        select(PurchaseOrder.product_id, PurchaseOrder.placed_on)
        .where(PurchaseOrder.product_id.in_(product_ids), PurchaseOrder.status != "cancelled")
    )).all():
        out.setdefault(pid, []).append(placed_on)
    return out


async def judged_warnings(db: AsyncSession, since: date, today: date) -> list[dict]:
    """The stockout and overstock warnings raised since `since`, each with its verdict and outcome (app/results.py)."""
    events = (await db.execute(
        select(DemandEvent).where(DemandEvent.kind.in_(RESULT_KINDS), DemandEvent.period_start >= since)
    )).scalars().all()
    ids = list({e.product_id for e in events})
    if not ids:
        return []
    daily, stockouts = await _daily_units(db, ids)
    out_days = await _out_of_stock_days(db, ids, stockouts, today)
    orders = await _order_dates(db, ids)
    coverage = await sales_coverage(db, today)
    rows = []
    for e in events:
        details = e.details or {}
        verdict = judge(e.kind, e.period_start, details, daily.get(e.product_id, {}), coverage, out_days.get(e.product_id, set()))
        end = warning_window_end(e.kind, e.period_start, details)
        ordered = end is not None and ordered_within(orders.get(e.product_id, []), e.period_start, end)
        rows.append({"kind": e.kind, "period_start": e.period_start, "verdict": verdict,
                     "outcome": classify(e.kind, verdict, ordered), "excess_value": details.get("excess_value")})
    return rows


@router.get("/monthly", response_model=MonthlyResultsResponse)
async def get_monthly_results(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MonthlyResultsResponse:
    """Stockouts avoided and dead stock reduced, per month the warnings were raised in. Months with no warnings are left out."""
    today = today_utc()
    rows = await judged_warnings(db, first_month_start(today, RESULTS_MONTHS), today)
    return MonthlyResultsResponse(
        currency=await org_currency(db, current_user.organization_id),
        months=[MonthlyResult(**m) for m in monthly_results(rows)],
    )
