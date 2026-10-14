"""Products with upside in the client's industries (app/upside.py): the list, a CSV of it, and the supplier cost a client types per product."""

import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, get_current_user
from app.db import get_db
from app.models import Organization, UpsideCost
from app.upside import UpsideOut, build_upside

router = APIRouter(prefix="/upside", tags=["upside"])
ASIN = Path(pattern="^[A-Z0-9]{10}$")
CSV_COLUMNS = (
    "score", "parts_used", "sales_speed", "virality", "returns", "title", "asin", "url", "price", "chart", "chart_rank", "chart_change",
    "phrase", "bought_past_month", "bought_before", "reviews", "reviews_per_day", "views_per_day", "supplier_cost", "cost_is_default",
    "referral_fee", "fulfilment_fee", "unit_margin", "monthly_upside",
)


class CostIn(BaseModel):
    supplier_cost: float = Field(ge=0, le=100_000)


async def _list(current_user: CurrentUser, db: AsyncSession) -> UpsideOut:
    org = await db.get(Organization, current_user.organization_id)
    if org is None:
        raise HTTPException(status_code=404, detail="Organization not found")
    return await build_upside(db, org)


@router.get("", response_model=UpsideOut)
async def upside(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> UpsideOut:
    return await _list(current_user, db)


@router.get(".csv")
async def upside_csv(current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> Response:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow((*CSV_COLUMNS, "social_growth_pct"))
    for item in (await _list(current_user, db)).items:
        row = item.model_dump()
        growth = "; ".join(f"{k} {v:+.1f}%/week" for k, v in item.social_growth_pct.items())
        # A title starting with = + - @ would run as a formula in a spreadsheet: quote it as text.
        writer.writerow([("'" + str(row[c])) if c == "title" and str(row[c])[:1] in "=+-@" else row[c] for c in CSV_COLUMNS] + [growth])
    return Response(out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="products-with-upside.csv"'})


@router.put("/costs/{asin}", status_code=204)
async def set_cost(payload: CostIn, asin: str = ASIN, current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> None:
    stmt = pg_insert(UpsideCost).values(organization_id=current_user.organization_id, asin=asin, supplier_cost=payload.supplier_cost)
    await db.execute(stmt.on_conflict_do_update(index_elements=["organization_id", "asin"], set_={"supplier_cost": payload.supplier_cost}))
    await db.commit()


@router.delete("/costs/{asin}", status_code=204)
async def reset_cost(asin: str = ASIN, current_user: CurrentUser = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> None:
    await db.execute(delete(UpsideCost).where(UpsideCost.asin == asin))
    await db.commit()
