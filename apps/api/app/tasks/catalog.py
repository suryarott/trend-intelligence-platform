"""Celery task: parse an uploaded catalog CSV into `products` rows.

Sprint 1-2 exit criteria requires row-level error handling ("Row 12:
missing description") rather than an all-or-nothing upload. A row missing
a required column is rejected and recorded; everything else in the file
still gets processed. A row that parses fine but fails LLM attribute
extraction (Anthropic outage, rate limit, etc.) is NOT rejected — the
product is still created without category/tags rather than losing the
whole row over a non-essential enrichment step. The two cases are kept in
separate counters (see CatalogUpload.error_count vs. the "warning" entries
inside CatalogUpload.errors) so the UI can tell "your CSV had a problem"
apart from "the model had a problem, your data is fine".
"""

from __future__ import annotations

import asyncio
import csv
import io
import uuid
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.db import set_tenant
from app.llm import get_llm_client
from app.models import CatalogUpload, Product
from app.worker import celery_app

REQUIRED_COLUMNS = ("name", "description")


@celery_app.task(name="app.tasks.catalog.parse_catalog_csv")
def parse_catalog_csv(upload_id: str, organization_id: str, csv_content: str) -> dict:
    """Sync Celery entrypoint — bridges into the async DB/LLM layer via
    asyncio.run(), since the rest of the app is async-first (asyncpg) but
    Celery workers run tasks in a plain sync process.
    """
    return asyncio.run(_parse_catalog_csv(upload_id, organization_id, csv_content))


async def _parse_catalog_csv(upload_id: str, organization_id: str, csv_content: str) -> dict:
    # Deliberately NOT app.db's shared AsyncSessionLocal/engine: that engine
    # is a module-level singleton created once at import time, and asyncpg's
    # connection pool binds to whichever event loop first uses it. Every
    # call to this function runs inside a brand-new loop (asyncio.run() in
    # parse_catalog_csv above), so a second task in the same long-lived
    # worker process hits "Future attached to a different loop" the moment
    # it touches a connection the first task's now-closed loop already
    # claimed. A fresh engine per invocation, disposed at the end, sidesteps
    # this — the extra pool spin-up per task doesn't matter at catalog-
    # upload volumes. (This bit the very first browser click-through of
    # this flow — the docker-exec smoke test only ever ran one upload per
    # container lifetime, so it never exercised a second task.)
    engine = create_async_engine(settings.database_url, echo=False)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        return await _run(upload_id, organization_id, csv_content, session_factory)
    finally:
        await engine.dispose()


async def _run(upload_id: str, organization_id: str, csv_content: str, session_factory) -> dict:
    async with session_factory() as db:
        await set_tenant(db, organization_id)

        upload = await db.get(CatalogUpload, uuid.UUID(upload_id))
        if upload is None:
            raise RuntimeError(f"CatalogUpload {upload_id} not found — was it committed before dispatch?")

        upload.status = "processing"
        await db.commit()
        # SET LOCAL is scoped to the transaction that commit() just closed
        # (app/db.py::set_tenant) — every RLS-protected write past this point
        # needs it re-asserted, or the final UPDATE below silently matches
        # zero rows (RLS makes the row invisible, not an outright error) and
        # SQLAlchemy raises "expected to update 1 row(s); 0 were matched".
        await set_tenant(db, organization_id)

        try:
            result = await _process_rows(db, upload, organization_id, csv_content)
        except Exception as exc:  # noqa: BLE001 — must not leave the upload stuck at "processing"
            # A failed flush leaves the session in "pending rollback" — it
            # must be rolled back (which also drops the SET LOCAL from the
            # aborted transaction) before this session can run anything else.
            await db.rollback()
            await set_tenant(db, organization_id)
            upload = await db.get(CatalogUpload, uuid.UUID(upload_id))
            if upload is not None:
                upload.status = "failed"
                upload.errors = [{"row": 0, "severity": "error", "message": f"Upload processing failed: {exc}"}]
                upload.completed_at = datetime.now(timezone.utc)
                await db.commit()
            raise

        return result


async def _process_rows(db, upload: CatalogUpload, organization_id: str, csv_content: str) -> dict:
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

    entries: list[dict] = []  # both hard errors and soft extraction warnings
    row_errors = 0
    total_rows = 0

    for line_number, row in enumerate(reader, start=2):  # row 1 is the header
        total_rows += 1
        name = (row.get("name") or "").strip()
        description = (row.get("description") or "").strip()

        missing = [c for c in REQUIRED_COLUMNS if not (row.get(c) or "").strip()]
        if missing:
            row_errors += 1
            entries.append(
                {
                    "row": line_number,
                    "severity": "error",
                    "message": f"Row {line_number}: missing {', '.join(missing)}",
                }
            )
            continue

        product = Product(
            organization_id=uuid.UUID(organization_id),
            name=name,
            description=description,
            source="csv_upload",
        )

        try:
            # Looked up per-row, not once before the loop: get_llm_client()
            # itself can raise (no ANTHROPIC_API_KEY — see app/llm.py) and
            # that must be caught right here, same as any other extraction
            # failure, not left to blow up the whole task before any row —
            # including this one — gets processed.
            attrs = await get_llm_client().extract_attributes(f"{name}\n\n{description}")
            product.category = attrs["category"][0] if attrs.get("category") else None
            product.tags = attrs.get("tags") or None
            product.attributes = attrs
        except Exception as exc:  # noqa: BLE001 — extraction failure must not drop the row
            entries.append(
                {
                    "row": line_number,
                    "severity": "warning",
                    "message": f"Row {line_number}: product created but attribute extraction failed: {exc}",
                }
            )

        db.add(product)

    upload.status = "completed"
    upload.total_rows = total_rows
    upload.success_count = total_rows - row_errors
    upload.error_count = row_errors
    upload.errors = entries or None
    upload.completed_at = datetime.now(timezone.utc)
    await db.commit()

    return {"success_count": upload.success_count, "error_count": row_errors}
