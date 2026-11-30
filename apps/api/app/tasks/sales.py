"""Celery task: parse an uploaded sales-history CSV into `sales_history`
rows. Same row-level error-handling shape as app/tasks/catalog.py's
parse_catalog_csv (Sprint 1-2) — a bad row is rejected and recorded,
everything else in the file still gets processed.

Required columns: date, sku, units sold. Optional: revenue, discount, sales channel, returns (units sent back) and
promo (a promotion label, or yes/no) — the last two let the forecast (app/demand_forecast.py) read demand cleanly.
Headers are matched the way the catalogue import does it (any case, common alternative names, app/sales_fields.py);
dates may be ISO, US, day-first or written out; the separator may be a comma, semicolon or tab; the file may be UTF-8
or Windows-encoded. A row whose sku
matches no product yet is still kept (product_id NULL) rather than
rejected — the same graceful-degradation instinct as BR-014: the catalog
upload that would resolve it might simply not have happened yet; it gets
linked later by link_unmatched_sales() when a product with that SKU is
added.

A row is a day's total for (sku, date, sales_channel). Re-uploading a
file that overlaps an earlier one REPLACES those days rather than adding
them again (each key gets a stable external_id and is upserted) — before
2026-09-27 a re-upload silently double-counted every overlapping day,
which would have inflated every forecast. Several rows for the same key
within one file (e.g. one row per order) are summed first.

An Amazon.in All Orders or Flipkart Sales Report file is recognised from its header row and kept per order line
instead (app/marketplace_reports.py explains why, and which columns it reads).
"""

from __future__ import annotations

import asyncio
import csv
import io
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.catalog_fields import sniff_delimiter
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.marketplace_reports import SALE, LineEvent, MarketplaceReport, detect_marketplace_report, sign_free
from app.models import Product, SalesHistory, SalesUpload
from app.sales_fields import canonical_header, parse_promo, parse_sale_date, parse_units, resolve_day_first
from app.worker import celery_app

REQUIRED_COLUMNS = ("date", "sku", "units_sold")
OPTIONAL_NUMERIC_COLUMNS = ("revenue", "discount")
_COLUMN_LABEL = {"date": "a date", "sku": "a SKU", "units_sold": "a units sold (quantity)"}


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


def _row_error(line_number: int, message: str) -> dict:
    return {"row": line_number, "severity": "error", "message": f"Row {line_number}: {message}"}


def _row_warning(line_number: int, message: str) -> dict:
    return {"row": line_number, "severity": "warning", "message": f"Row {line_number}: {message}"}


async def _process_rows(db, upload: SalesUpload, organization_id: str, csv_content: str) -> dict:
    reader = csv.DictReader(io.StringIO(csv_content), delimiter=sniff_delimiter(csv_content))
    fieldnames = reader.fieldnames or []
    report = detect_marketplace_report(fieldnames)
    colmap = {h: report.field_for(h) if report else canonical_header(h) for h in fieldnames if h}
    present = set(colmap.values())
    missing_columns = [c for c in REQUIRED_COLUMNS if c not in present]
    if missing_columns:
        upload.status = "failed"
        upload.total_rows = 0
        upload.error_count = 1
        found = ", ".join(h.strip() for h in fieldnames if h and h.strip()) or "no column headings"
        wanted = " and ".join(_COLUMN_LABEL[c] for c in missing_columns)
        upload.errors = [
            {
                "row": 0,
                "severity": "error",
                "message": (
                    f"We could not find {wanted} column. We found: {found}. Please rename the column(s) to "
                    "Date, SKU and Units Sold and upload again."
                ),
            }
        ]
        upload.completed_at = datetime.now(timezone.utc)
        await db.commit()
        return {"success_count": 0, "error_count": 1}

    rows = []
    for raw_row in reader:
        row: dict = {}
        for raw_name, value in raw_row.items():
            name = colmap.get(raw_name)
            if name and name not in row:  # first column wins if two headers mean the same thing
                row[name] = value
        rows.append(row)
    # A file that cannot show its date order is read the market's way: 05/10 is 5 October in India, May 10 in the US.
    day_first = resolve_day_first([(r.get("date") or "") for r in rows], settings.market)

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
    # (sku, date, channel) -> summed day totals; see module docstring.
    daily: dict[tuple, dict] = {}

    for line_number, row in enumerate(rows, start=2):  # row 1 is the header
        total_rows += 1
        sku = (row.get("sku") or "").strip()
        raw_date = (row.get("date") or "").strip()
        raw_units = (row.get("units_sold") or "").strip()
        if report:
            raw_units = sign_free(raw_units)

        missing = [c for c, v in (("sku", sku), ("date", raw_date), ("units sold", raw_units)) if not v]
        if missing:
            row_errors += 1
            entries.append(_row_error(line_number, f"missing {', '.join(missing)}"))
            continue

        sale_date = parse_sale_date(raw_date, day_first)
        if sale_date is None:
            row_errors += 1
            entries.append(_row_error(line_number, f"date '{raw_date}' is not a date we can read (try 2026-10-05 or 10/5/2026)"))
            continue
        if sale_date > datetime.now(timezone.utc).date() + timedelta(days=1):  # a day of slack for time zones ahead of UTC
            row_errors += 1
            entries.append(_row_error(line_number, f"date '{raw_date}' is in the future (read as {sale_date.isoformat()})"))
            continue

        try:
            units_sold = parse_units(raw_units)
        except ValueError as exc:
            row_errors += 1
            entries.append(_row_error(line_number, str(exc)))
            continue

        numeric_optional: dict[str, float | None] = {}
        for col in OPTIONAL_NUMERIC_COLUMNS:
            raw_val = (row.get(col) or "").strip()
            if not raw_val:
                numeric_optional[col] = None
                continue
            try:
                numeric_optional[col] = float(_clean_money(sign_free(raw_val) if report else raw_val))
            except ValueError:
                entries.append(_row_warning(line_number, f"'{col}' value '{raw_val}' is not numeric — stored as null"))
                numeric_optional[col] = None

        returned = None
        raw_returned = (row.get("returned_units") or "").strip()
        if raw_returned:
            try:
                returned = parse_units(raw_returned, "returns")
            except ValueError:
                entries.append(_row_warning(line_number, f"returns '{raw_returned}' is not a number of units — ignored"))

        channel = (row.get("sales_channel") or "").strip() or None
        if report:
            try:
                event = report.classify(row)
            except ValueError as exc:
                row_errors += 1
                entries.append(_row_error(line_number, str(exc)))
                continue
            line = daily.setdefault(
                (sku, sale_date, channel or report.default_channel, event.line_id),
                {"units_sold": 0, "revenue": None, "discount": None, "returned_units": None, "promo": None},
            )
            _add_marketplace_event(line, event, units_sold, numeric_optional, parse_promo(row.get("promo")))
            continue
        key = (sku, sale_date, channel)
        agg = daily.setdefault(key, {"units_sold": 0, "revenue": None, "discount": None, "returned_units": None, "promo": None})
        agg["units_sold"] += units_sold
        for col in OPTIONAL_NUMERIC_COLUMNS:
            if numeric_optional[col] is not None:
                agg[col] = (agg[col] or 0.0) + numeric_optional[col]
        if returned is not None:
            agg["returned_units"] = (agg["returned_units"] or 0) + returned
        promo = parse_promo(row.get("promo"))
        if promo and not agg["promo"]:
            agg["promo"] = promo

    if report:
        _floor_lines(daily)
    unmatched: set[str] = set()
    for (sku, sale_date, channel, *line), agg in daily.items():
        product_id = sku_to_product_id.get(sku)
        if product_id is None:
            unmatched.add(sku)
        values = dict(
            organization_id=uuid.UUID(organization_id),
            product_id=product_id,
            sku=sku,
            sale_date=sale_date,
            units_sold=agg["units_sold"],
            revenue=agg["revenue"],
            discount=agg["discount"],
            returned_units=agg["returned_units"],
            promo=agg["promo"],
            sales_channel=channel,
            source="csv_upload",
            upload_id=upload.id,
            external_id=_external_id(organization_id, report, sku, sale_date, channel, line),
        )
        await db.execute(
            pg_insert(SalesHistory)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["source", "external_id"],
                index_where=text("external_id IS NOT NULL"),
                set_={k: values[k] for k in ("product_id", "units_sold", "revenue", "discount", "returned_units", "promo", "upload_id")},
            )
        )
    if unmatched:
        sample = ", ".join(sorted(unmatched)[:10]) + (" …" if len(unmatched) > 10 else "")
        entries.append(
            {
                "row": 0,
                "severity": "warning",
                "message": f"{len(unmatched)} SKU(s) match no product in your catalog yet ({sample}). "
                "Sales were kept and will link automatically once those SKUs are added.",
            }
        )

    upload.status = "completed"
    upload.total_rows = total_rows
    upload.success_count = total_rows - row_errors
    upload.error_count = row_errors
    upload.errors = entries or None
    upload.completed_at = datetime.now(timezone.utc)
    await db.commit()

    return {"success_count": upload.success_count, "error_count": row_errors}


def _add_marketplace_event(
    line: dict, event: LineEvent, units: int, money: dict[str, float | None], promo: str | None
) -> None:
    """Fold one marketplace report row into its order line's running totals (netted; _floor_lines clamps them)."""
    if event.family == SALE:
        line["units_sold"] += event.sign * units
        if event.sign > 0:
            for col, value in money.items():
                if value is not None:
                    line[col] = (line[col] or 0.0) + value
            line["promo"] = line["promo"] or promo
        return
    line["returned_units"] = (line["returned_units"] or 0) + event.sign * units


def _floor_lines(daily: dict[tuple, dict]) -> None:
    """No order line below 0 units: a cancellation or return cancellation whose first event was in an earlier
    report leaves that line at 0, which also replaces the earlier report's count of it."""
    for line in daily.values():
        line["units_sold"] = max(0, line["units_sold"])
        if line["returned_units"] is not None:
            line["returned_units"] = max(0, line["returned_units"])


def _external_id(organization_id: str, report: MarketplaceReport | None, sku: str, sale_date, channel, line: list) -> str:
    """The upsert key: a day's total for a plain sales file, one order line for a marketplace report."""
    if report:
        return f"{organization_id}:{report.name}:{line[0]}"
    return f"{organization_id}:{sku}:{sale_date.isoformat()}:{channel or ''}"


def _clean_money(raw: str) -> str:
    """"$1,200.50" / "1.200,50" / "89,50" -> a plain number string, the same reading prices get in the catalogue."""
    from app.catalog_fields import _plain_number

    return _plain_number(raw)


async def link_unmatched_sales(db, organization_id) -> int:
    """Attach sales rows that arrived before their product did: any
    sales_history row with no product_id whose SKU now matches a product
    in the same org. Caller commits. Returns rows linked."""
    org_uuid = organization_id if isinstance(organization_id, uuid.UUID) else uuid.UUID(str(organization_id))
    products = (
        await db.execute(
            select(Product.sku, Product.id).where(Product.organization_id == org_uuid, Product.sku.is_not(None))
        )
    ).all()
    linked = 0
    for sku, product_id in products:
        result = await db.execute(
            update(SalesHistory)
            .where(
                SalesHistory.organization_id == org_uuid,
                SalesHistory.product_id.is_(None),
                SalesHistory.sku == sku,
            )
            .values(product_id=product_id)
        )
        linked += result.rowcount or 0
    return linked
