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

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import SalesUpload
from app.tasks.sales import parse_sales_csv

router = APIRouter(prefix="/sales", tags=["sales"])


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
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only .csv files are accepted")

    raw = await file.read()
    try:
        csv_text = raw.decode("utf-8-sig")  # -sig strips the BOM Excel sometimes adds
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"CSV must be UTF-8 encoded: {exc}"
        ) from exc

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
