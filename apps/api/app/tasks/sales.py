"""Celery task: parse an uploaded sales-history CSV into `sales_history`
rows. Same row-level error-handling shape as app/tasks/catalog.py's
parse_catalog_csv (Sprint 1-2) — a bad row is rejected and recorded,
everything else in the file still gets processed.

Required columns: date, sku, units_sold. Optional: revenue, discount,
sales_channel — matching the CSV schema docs/FORECASTING_ENGINE_PLAN.md's
research source proposed (date/SKU/quantity/revenue). A row whose sku
matches no product yet is still kept (product_id NULL) rather than
rejected — the same graceful-degradation instinct as BR-014: the catalog
upload that would resolve it might simply not have happened yet.
"""

from __future__ import annotations

import asyncio
import csv
import io
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.db import fresh_worker_session, set_tenant
from app.models import Product, SalesHistory, SalesUpload
from app.worker import celery_app

REQUIRED_COLUMNS = ("date", "sku", "units_sold")
OPTIONAL_NUMERIC_COLUMNS = ("revenue", "discount")


@celery_app.task(name="app.tasks.sales.parse_sales_csv")
def parse_sales_csv(upload_id: str, organization_id: str, csv_content: str) -> dict:
    """Sync Celery entrypoint — see app/tasks/catalog.py's identical
    docstring on why asyncio.run() bridges into the async DB layer here."""
    return asyncio.run(_parse_sales_csv(upload_id, organization_id, csv_content))


async def _parse_sales_csv(upload_id: str, organization_id: str, csv_content: str) -> dict:
    # fresh_worker_session(), not app.db's shared AsyncSessionLocal — see
    # that function's own docstring (hit for real on catalog uploads first).
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)

        upload = await db.get(SalesUpload, uuid.UUID(upload_id))
        if upload is None:
            raise RuntimeError(f"SalesUpload {upload_id} not found — was it committed before dispatch?")

        upload.status = "processing"
        await db.commit()
        # SET LOCAL is scoped to the transaction that commit() just closed —
        # re-assert before any further RLS-protected write, same reasoning
        # as parse_catalog_csv.
        await set_tenant(db, organization_id)

        try:
            result = await _process_rows(db, upload, organization_id, csv_content)
        except Exception as exc:  # noqa: BLE001 — must not leave the upload stuck at "processing"
            await db.rollback()
            await set_tenant(db, organization_id)
            upload = await db.get(SalesUpload, uuid.UUID(upload_id))
            if upload is not None:
                upload.status = "failed"
                upload.errors = [{"row": 0, "severity": "error", "message": f"Upload processing failed: {exc}"}]
                upload.completed_at = datetime.now(timezone.utc)
                await db.commit()
            raise

        return result


def _parse_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


async def _process_rows(db, upload: SalesUpload, organization_id: str, csv_content: str) -> dict:
    reader = csv.DictReader(io.StringIO(csv_content))
    fieldnames = reader.fieldnames or []
    missing_columns = [c for c in REQUIRED_COLUMNS if c not in fieldnames]
    if missing_columns:
        upload.status = "failed"
        upload.total_rows = 0
        upload.error_count = 1
        upload.errors = [
            {"row": 0, "severity": "error", "message": f"Missing required column(s): {', '.join(missing_columns)}"}
        ]
        upload.completed_at = datetime.now(timezone.utc)
        await db.commit()
        return {"success_count": 0, "error_count": 1}

    # SKU -> product_id, looked up once for the whole file rather than
    # per-row — this org's catalog doesn't change mid-upload.
    sku_to_product_id = {
        row.sku: row.id
        for row in (
            await db.execute(select(Product.id, Product.sku).where(Product.sku.is_not(None)))
        ).all()
    }

    entries: list[dict] = []
    row_errors = 0
    total_rows = 0

    for line_number, row in enumerate(reader, start=2):  # row 1 is the header
        total_rows += 1
        sku = (row.get("sku") or "").strip()
        raw_date = (row.get("date") or "").strip()
        raw_units = (row.get("units_sold") or "").strip()

        missing = [c for c, v in (("sku", sku), ("date", raw_date), ("units_sold", raw_units)) if not v]
        if missing:
            row_errors += 1
            entries.append(
                {"row": line_number, "severity": "error", "message": f"Row {line_number}: missing {', '.join(missing)}"}
            )
            continue

        sale_date = _parse_date(raw_date)
        if sale_date is None:
            row_errors += 1
            entries.append(
                {
                    "row": line_number,
                    "severity": "error",
                    "message": f"Row {line_number}: date '{raw_date}' is not ISO format (YYYY-MM-DD)",
                }
            )
            continue

        try:
            units_sold = int(raw_units)
            if units_sold < 0:
                raise ValueError("negative units_sold")
        except ValueError:
            row_errors += 1
            entries.append(
                {
                    "row": line_number,
                    "severity": "error",
                    "message": f"Row {line_number}: units_sold '{raw_units}' is not a non-negative integer",
                }
            )
            continue

        numeric_optional: dict[str, float | None] = {}
        bad_optional = False
        for col in OPTIONAL_NUMERIC_COLUMNS:
            raw_val = (row.get(col) or "").strip()
            if not raw_val:
                numeric_optional[col] = None
                continue
            try:
                numeric_optional[col] = float(raw_val)
            except ValueError:
                bad_optional = True
                entries.append(
                    {
                        "row": line_number,
                        "severity": "warning",
                        "message": f"Row {line_number}: '{col}' value '{raw_val}' is not numeric — stored as null",
                    }
                )
                numeric_optional[col] = None
        del bad_optional  # recorded as a warning above, not a row-level error

        product_id = sku_to_product_id.get(sku)
        if product_id is None:
            entries.append(
                {
                    "row": line_number,
                    "severity": "warning",
                    "message": f"Row {line_number}: sku '{sku}' matches no product in the catalog yet — kept, unresolved",
                }
            )

        db.add(
            SalesHistory(
                organization_id=uuid.UUID(organization_id),
                product_id=product_id,
                sku=sku,
                sale_date=sale_date,
                units_sold=units_sold,
                revenue=numeric_optional["revenue"],
                discount=numeric_optional["discount"],
                sales_channel=(row.get("sales_channel") or "").strip() or None,
                source="csv_upload",
                upload_id=upload.id,
            )
        )

    upload.status = "completed"
    upload.total_rows = total_rows
    upload.success_count = total_rows - row_errors
    upload.error_count = row_errors
    upload.errors = entries or None
    upload.completed_at = datetime.now(timezone.utc)
    await db.commit()

    return {"success_count": upload.success_count, "error_count": row_errors}
