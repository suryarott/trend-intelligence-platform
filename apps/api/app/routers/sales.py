"""Sprint 11 (docs/FORECASTING_ENGINE_PLAN.md) — historical sales-data
upload. Same shape as products.py's CSV catalog upload: accept a CSV,
create a tracking row, dispatch a Celery task, poll for completion.

This is a prerequisite for the forecasting engine, not the engine itself —
the platform has never collected sales history before Sprint 11 (see the
plan doc's §1.1 gap analysis), so this endpoint exists purely to start
filling `sales_history` for demo/test data now and pilot orgs from
Sprint 13 onward.
"""

import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.catalog_fields import decode_csv_bytes
from app.db import get_db
from app.models import SalesHistory, SalesUpload
from app.tasks.sales import parse_sales_csv

router = APIRouter(prefix="/sales", tags=["sales"])

# .txt / .tsv: Amazon's All Orders report downloads as tab-separated text (app/marketplace_reports.py).
SALES_FILE_EXTENSIONS = (".csv", ".txt", ".tsv")


class SalesUploadResponse(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    total_rows: int | None
    success_count: int
    error_count: int
    errors: list[dict] | None

    class Config:
        from_attributes = True


@router.get("/uploads/{upload_id}", response_model=SalesUploadResponse)
async def get_sales_upload(
    upload_id: uuid.UUID,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SalesUploadResponse:
    upload = await db.get(SalesUpload, upload_id)
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sales upload not found")
    return SalesUploadResponse.model_validate(upload)


@router.post("/upload", response_model=SalesUploadResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_sales_history(
    file: UploadFile = File(...),
    # Same role gate as catalog upload (§34): client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> SalesUploadResponse:
    filename = file.filename or ""
    if not filename.lower().endswith(SALES_FILE_EXTENSIONS):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Only .csv, .txt or .tsv files are accepted"
        )

    csv_text = decode_csv_bytes(await file.read())  # UTF-8 (BOM or not) or Windows-1252, as Excel saves it

    upload = SalesUpload(organization_id=current_user.organization_id, filename=filename, status="pending")
    db.add(upload)
    await db.commit()
    # No db.refresh() — see products.py::create_product for why that would
    # fail against this RLS-protected table post-commit.

    # The Celery worker is a separate process with its own DB connection —
    # the upload row above has to be committed before dispatch or the
    # worker's lookup in app/tasks/sales.py races the commit.
    parse_sales_csv.delay(str(upload.id), str(current_user.organization_id), csv_text)

    return SalesUploadResponse.model_validate(upload)


# Same threshold apps/forecasting-engine's forecast_outcomes job gates on.
MINIMUM_WEEKS_FOR_FORECASTING = 8


class SalesUploadSummary(BaseModel):
    id: uuid.UUID
    filename: str
    status: str
    success_count: int
    error_count: int
    created_at: datetime | None

    class Config:
        from_attributes = True


class SalesSummaryResponse(BaseModel):
    days_recorded: int  # distinct (sku, day, channel) rows
    first_date: date | None
    last_date: date | None
    weeks_of_history: float
    forecasting_ready: bool
    weeks_until_ready: float
    skus: int
    matched_skus: int
    unmatched_skus: list[str]  # up to 20, for the "add these to your catalog" hint
    unmatched_sku_count: int
    units_last_30_days: int
    recent_uploads: list[SalesUploadSummary]


@router.get("/summary", response_model=SalesSummaryResponse)
async def get_sales_summary(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SalesSummaryResponse:
    """What the Sales Data screen shows: how much history exists, whether
    it's enough for forecasting yet, and which SKUs don't match a product.
    RLS scopes every query to the caller's org."""
    first, last, rows = (
        await db.execute(select(func.min(SalesHistory.sale_date), func.max(SalesHistory.sale_date), func.count()))
    ).one()
    weeks = round((last - first).days / 7, 1) if first and last else 0.0

    sku_rows = (
        await db.execute(
            select(SalesHistory.sku, func.bool_or(SalesHistory.product_id.is_not(None))).group_by(SalesHistory.sku)
        )
    ).all()
    unmatched = sorted(sku for sku, matched in sku_rows if not matched and sku)

    since = (last or date.today()) - timedelta(days=30)
    units_30 = await db.scalar(
        select(func.coalesce(func.sum(SalesHistory.units_sold), 0)).where(SalesHistory.sale_date > since)
    )
    uploads = (
        (await db.execute(select(SalesUpload).order_by(SalesUpload.created_at.desc()).limit(5))).scalars().all()
    )
    return SalesSummaryResponse(
        days_recorded=rows,
        first_date=first,
        last_date=last,
        weeks_of_history=weeks,
        forecasting_ready=weeks >= MINIMUM_WEEKS_FOR_FORECASTING,
        weeks_until_ready=max(0.0, round(MINIMUM_WEEKS_FOR_FORECASTING - weeks, 1)),
        skus=len(sku_rows),
        matched_skus=len(sku_rows) - len(unmatched),
        unmatched_skus=unmatched[:20],
        unmatched_sku_count=len(unmatched),
        units_last_30_days=int(units_30 or 0),
        recent_uploads=[SalesUploadSummary.model_validate(u) for u in uploads],
    )
