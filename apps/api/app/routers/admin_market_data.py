"""Admin -> Market data: manual marketplace uploads (India version 1, docs/INDIA_RELEASE_PLAN.md) into marketplace_listing_snapshots.

POST /admin/market-data/listings        a listing-snapshot CSV (app/market_uploads.py): checked row by row, good rows stored, bad rows reported
GET  /admin/market-data                 what is stored: rows per marketplace, country, source and capture day (the last 90 days)
GET  /admin/market-data/template.csv    the column headers and one example row

Platform admins only; every upload is written to the audit log. Market data shared by every client of the market (no RLS).
"""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import write_audit_log
from app.auth.dependencies import CurrentUser, require_role
from app.catalog_fields import decode_csv_bytes
from app.db import get_db
from app.market_uploads import MAX_ERRORS, TEMPLATE, MissingColumns, parse_listings
from app.models import MarketplaceListingSnapshot

router = APIRouter(prefix="/admin/market-data", tags=["admin"])
_ADMIN_ROLES = ("super_admin", "platform_admin")
MAX_BYTES = 20 * 1024 * 1024
CHUNK = 1000  # rows per INSERT: 22 columns each stays far under Postgres's parameter limit
SUMMARY_DAYS = 90


class UploadResult(BaseModel):
    filename: str
    read: int
    inserted: int
    already_stored: int  # good rows whose capture was uploaded before (same marketplace, day, page, query, city, product)
    duplicates: int  # rows repeating an earlier row of the same file
    rejected: int
    errors: list[dict]  # [{line, message}], at most MAX_ERRORS
    captures: list[dict]  # [{marketplace, country, captured_on, rows}]


class CaptureSummary(BaseModel):
    marketplace: str
    country: str
    source: str
    captured_on: date
    queries: int
    rows: int


@router.post("/listings", response_model=UploadResult)
async def upload_listings(
    file: UploadFile = File(...),
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> UploadResult:
    filename = file.filename or ""
    if not filename.lower().endswith(".csv"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only .csv files are accepted")
    raw = await file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"The file is over {MAX_BYTES // (1024 * 1024)} MB: split it by marketplace or day")
    try:
        rows, report = parse_listings(decode_csv_bytes(raw))
    except MissingColumns as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{exc}. Download the template for the column names.") from None
    inserted = 0
    for i in range(0, len(rows), CHUNK):
        stmt = (pg_insert(MarketplaceListingSnapshot).values(rows[i:i + CHUNK])
                .on_conflict_do_nothing(constraint="uq_marketplace_listings_capture").returning(MarketplaceListingSnapshot.id))
        inserted += len((await db.execute(stmt)).all())
    captures: dict[tuple, int] = {}
    for r in rows:
        key = (r["marketplace"], r["country"], r["captured_on"])
        captures[key] = captures.get(key, 0) + 1
    capture_list = [{"marketplace": m, "country": c, "captured_on": d.isoformat(), "rows": n} for (m, c, d), n in sorted(captures.items())]
    await write_audit_log(db, current_user.user_id, action="market_data.upload", entity_type="marketplace_listing_snapshots", entity_id=None,
                          details={"filename": filename[:200], "read": report["read"], "inserted": inserted, "rejected": report["rejected"],
                                   "captures": capture_list[:20]})
    await db.commit()
    return UploadResult(filename=filename, read=report["read"], inserted=inserted, already_stored=len(rows) - inserted,
                        duplicates=report["duplicates"], rejected=report["rejected"], errors=report["errors"][:MAX_ERRORS], captures=capture_list)


@router.get("", response_model=list[CaptureSummary])
async def market_data_summary(
    current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> list[CaptureSummary]:
    t = MarketplaceListingSnapshot
    rows = await db.execute(
        select(t.marketplace, t.country, t.source, t.captured_on, func.count(func.distinct(t.query)), func.count())
        .where(t.captured_on >= date.today() - timedelta(days=SUMMARY_DAYS))
        .group_by(t.marketplace, t.country, t.source, t.captured_on)
        .order_by(t.captured_on.desc(), t.marketplace)
    )
    return [CaptureSummary(marketplace=m, country=c, source=s, captured_on=d, queries=q, rows=n) for m, c, s, d, q, n in rows.all()]


@router.get("/template.csv")
async def market_data_template(current_user: CurrentUser = Depends(require_role(*_ADMIN_ROLES))) -> Response:
    return Response(TEMPLATE, media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="marketplace-listings-template.csv"'})
