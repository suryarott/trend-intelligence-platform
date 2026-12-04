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
import re
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.catalog_fields import (
    check_launch_date,
    clean_count,
    clean_fsn,
    clean_image_url,
    clean_lead_time_days,
    clean_money,
    clean_price,
    clean_rate,
    clean_sku,
    clean_supplier,
    sniff_delimiter,
    split_category,
)
from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.llm import get_llm_client
from app.models import CatalogUpload, Organization, Product, ProductInventory
from app.plan_limits import product_limit_message, product_room
from app.sales_fields import parse_sale_date, resolve_day_first
from app.search_phrase import keep_client_phrase
from app.scrape_jobs import queue_catalog_reads
from app.stock import record_stock
from app.worker import celery_app

# Only the product name is required. Most product exports have no description; when it is missing the name
# stands in, so categorising and matching still work (2026-10-05: a client's file was refused for lacking it).
REQUIRED_COLUMNS = ("name",)
# Optional: sku (re-uploading a SKU updates that product instead of adding
# a duplicate — and it's how sales rows are matched to products),
# category (a CATEGORY_TAXONOMY key, or the client's own label), image_url,
# price, launch_date (migration 0105), flipkart_fsn (migration 0108) and the inventory fields (INVENTORY_FIELDS)
# that feed the restock recommendation.
INVENTORY_FIELDS = ("current_stock", "avg_weekly_sell_through", "lead_time_days", "moq", "safety_stock_days", "supplier", "unit_cost")
OPTIONAL_COLUMNS = ("sku", "category", "image_url", "price", "launch_date", "flipkart_fsn", *INVENTORY_FIELDS)

# Headers are matched ignoring case, spacing and punctuation, so the
# onboarding sheet's own wording works as-is: "SKU", "Product Name",
# "Avg Wkly Sell-Through", "Lead Time", "MOQ"...
# AI attribute calls in flight at once during an import: 10 products took ~4
# minutes one by one on a free model. Few enough not to trip provider rate limits.
_EXTRACTION_CONCURRENCY = 4

_HEADER_ALIASES = {
    # name
    "product_name": "name", "product_title": "name", "title": "name", "item_name": "name", "item": "name",
    "product": "name", "article": "name", "article_name": "name",
    # description
    "product_description": "description", "desc": "description", "details": "description", "long_description": "description",
    # sku
    "item_code": "sku", "product_code": "sku", "sku_code": "sku", "article_number": "sku", "item_number": "sku",
    # flipkart_fsn (Seller Hub calls it FSN)
    "fsn": "flipkart_fsn", "flipkart_id": "flipkart_fsn", "flipkart_product_id": "flipkart_fsn",
    # price
    "unit_price": "price", "selling_price": "price", "retail_price": "price", "sale_price": "price", "mrp": "price",
    # launch date
    "launch": "launch_date", "launched": "launch_date", "launched_on": "launch_date", "launch_day": "launch_date",
    "listing_date": "launch_date", "listed_on": "launch_date", "go_live_date": "launch_date", "live_date": "launch_date",
    "release_date": "launch_date", "date_added": "launch_date", "first_available_date": "launch_date",
    # stock
    "stock": "current_stock", "stock_on_hand": "current_stock", "qty_on_hand": "current_stock", "on_hand": "current_stock",
    "inventory": "current_stock", "quantity": "current_stock", "qty": "current_stock", "stock_qty": "current_stock",
    # sell-through
    "avg_wkly_sell_through": "avg_weekly_sell_through", "avg_weekly_sales": "avg_weekly_sell_through",
    "weekly_sell_through": "avg_weekly_sell_through", "weekly_sales": "avg_weekly_sell_through",
    "avg_weekly_sale": "avg_weekly_sell_through", "units_per_week": "avg_weekly_sell_through",
    # lead time and minimum order
    "lead_time": "lead_time_days", "leadtime": "lead_time_days", "lead_time_in_days": "lead_time_days",
    "minimum_order_quantity": "moq", "min_order_quantity": "moq", "min_order_qty": "moq",
    "safety_stock": "safety_stock_days",
    # supplier
    "vendor": "supplier", "supplier_name": "supplier", "vendor_name": "supplier",
    # what a unit costs the client to buy (not the selling price)
    "cost": "unit_cost", "cost_price": "unit_cost", "unit_cost_price": "unit_cost", "landed_cost": "unit_cost",
    "purchase_price": "unit_cost", "buy_price": "unit_cost", "cogs": "unit_cost", "cost_per_unit": "unit_cost", "wholesale_price": "unit_cost",
}


def canonical_header(header: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")
    return _HEADER_ALIASES.get(key, key)


def _canonical_row(row: dict, colmap: dict) -> dict:
    out: dict = {}
    for raw, value in row.items():
        name = colmap.get(raw)
        if name and name not in out:  # first column wins if two headers mean the same thing
            out[name] = value
    return out


def clean_launch_date(value, day_first: bool, today: date) -> date | None:
    """A launch date cell ("2026-03-01", "01/03/2026", "1 Mar 2026"); blank = not given, unreadable = a row error."""
    text = (value or "").strip()
    if not text:
        return None
    parsed = parse_sale_date(text, day_first)
    if parsed is None:
        raise ValueError(f"launch date '{text}' is not a date we can read (use YYYY-MM-DD)")
    return check_launch_date(parsed, today)


def clean_inventory(row: dict) -> dict:
    """The inventory fields this row actually provides (blank = not provided)."""
    parsed = {
        "current_stock": clean_count(row.get("current_stock"), "current stock"),
        "avg_weekly_sell_through": clean_rate(row.get("avg_weekly_sell_through"), "avg weekly sell-through"),
        "lead_time_days": clean_lead_time_days(row.get("lead_time_days")),
        "moq": clean_count(row.get("moq"), "MOQ", minimum=1),
        "safety_stock_days": clean_count(row.get("safety_stock_days"), "safety stock days"),
        "supplier": clean_supplier(row.get("supplier")),
        "unit_cost": clean_money(row.get("unit_cost"), "unit cost"),
    }
    return {k: v for k, v in parsed.items() if v is not None}


async def save_inventory(db, product_id: uuid.UUID, organization_id: uuid.UUID, fields: dict, stock_source: str = "csv") -> None:
    """Create or update a product's inventory row with just these fields.
    The product must already be flushed (it needs an id). A stock count is
    recorded with its date and source (app/stock.py)."""
    if not fields:
        return
    inventory = await db.get(ProductInventory, product_id)
    if inventory is None:
        inventory = ProductInventory(product_id=product_id, organization_id=organization_id)
        db.add(inventory)
    for field, value in fields.items():
        if field == "current_stock":
            db.add(record_stock(inventory, value, stock_source))
        else:
            setattr(inventory, field, value)


@celery_app.task(name="app.tasks.catalog.parse_catalog_csv")
def parse_catalog_csv(upload_id: str, organization_id: str, csv_content: str) -> dict:
    """Sync Celery entrypoint — bridges into the async DB/LLM layer via
    asyncio.run(), since the rest of the app is async-first (asyncpg) but
    Celery workers run tasks in a plain sync process.
    """
    return asyncio.run(_parse_catalog_csv(upload_id, organization_id, csv_content))


async def _parse_catalog_csv(upload_id: str, organization_id: str, csv_content: str) -> dict:
    # fresh_worker_session(), not app.db's shared AsyncSessionLocal — see
    # its docstring for why reusing that singleton across Celery task
    # invocations raises "Future attached to a different loop" (hit for
    # real the first time this flow got two uploads through one worker
    # process; the docker-exec smoke test never caught it since it only
    # ever ran one upload per container lifetime).
    async with fresh_worker_session() as db:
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
    reader = csv.DictReader(io.StringIO(csv_content), delimiter=sniff_delimiter(csv_content))
    fieldnames = reader.fieldnames or []
    colmap = {h: canonical_header(h) for h in fieldnames if h}
    missing_columns = [c for c in REQUIRED_COLUMNS if c not in set(colmap.values())]
    if missing_columns:
        upload.status = "failed"
        upload.total_rows = 0
        upload.error_count = 1
        found = ", ".join(h.strip() for h in fieldnames if h and h.strip()) or "no column headings"
        upload.errors = [
            {
                "row": 0,
                "severity": "error",
                "message": (
                    "We could not find a product name column. "
                    f"We found: {found}. Please rename the column that holds the product names to \"Product Name\" and upload again."
                ),
            }
        ]
        upload.completed_at = datetime.now(timezone.utc)
        await db.commit()
        return {"success_count": 0, "error_count": 1}

    entries: list[dict] = []  # both hard errors and soft extraction warnings
    row_errors = 0
    total_rows = 0
    updated = 0  # rows that matched an existing product by SKU
    seen_skus: set[str] = set()
    pending: list[tuple] = []  # valid rows waiting for their attribute extraction
    # New products the plan still has room for (app/plan_limits.py); rows that update a product by SKU never count.
    org = await db.get(Organization, uuid.UUID(organization_id))
    started = datetime.now(timezone.utc)
    room = await product_room(db, org, started)
    rows = [_canonical_row(row, colmap) for row in reader]
    # One date order for the whole file, as the sales import does; a file that cannot show it follows the market's own.
    day_first = resolve_day_first([r.get("launch_date") or "" for r in rows], settings.market)

    for line_number, row in enumerate(rows, start=2):  # row 1 is the header
        total_rows += 1
        name = (row.get("name") or "").strip()
        description = (row.get("description") or "").strip() or name  # no description: the name stands in

        missing =[c for c in REQUIRED_COLUMNS if not (row.get(c) or "").strip()]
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

        try:
            sku = clean_sku(row.get("sku"))
            image_url = clean_image_url(row.get("image_url"))
            price = clean_price(row.get("price"))
            launch_date = clean_launch_date(row.get("launch_date"), day_first, started.date())
            flipkart_fsn = clean_fsn(row.get("flipkart_fsn"))
            inventory = clean_inventory(row)
        except ValueError as exc:
            row_errors += 1
            entries.append({"row": line_number, "severity": "error", "message": f"Row {line_number}: {exc}"})
            continue
        taxonomy_category, client_category = split_category(row.get("category"))

        existing = None
        if sku is not None:
            if sku in seen_skus:
                row_errors += 1
                entries.append(
                    {"row": line_number, "severity": "error",
                     "message": f"Row {line_number}: SKU {sku} appears more than once in this file"}
                )
                continue
            seen_skus.add(sku)
            existing = await db.scalar(
                select(Product).where(Product.organization_id == uuid.UUID(organization_id), Product.sku == sku).limit(1)
            )
        if existing is not None:
            product = existing
            product.name, product.description = name, description
            product.image_url = image_url or product.image_url
            if price is not None:
                product.price = price
            if launch_date is not None:
                product.launch_date = launch_date
            if flipkart_fsn is not None:
                product.flipkart_fsn = flipkart_fsn
            updated += 1
        elif room <= 0:
            row_errors += 1
            entries.append({"row": line_number, "severity": "error",
                            "message": f"Row {line_number}: not added. {product_limit_message(org, started)}"})
            continue
        else:
            room -= 1
            product = Product(
                organization_id=uuid.UUID(organization_id),
                name=name,
                description=description,
                sku=sku,
                image_url=image_url,
                price=price,
                launch_date=launch_date,
                flipkart_fsn=flipkart_fsn,
                source="csv_upload",
            )

        # The AI attribute call is the slow part (about 20s a product on a free
        # model), so rows are only collected here and extracted together below.
        pending.append((line_number, product, name, description, taxonomy_category, client_category, inventory, existing))

    # At most _EXTRACTION_CONCURRENCY calls in flight. get_llm_client() is
    # looked up per call, not once before: it can itself raise (no API key —
    # see app/llm.py) and that must be caught as any other extraction failure,
    # not blow up the whole task before any row gets processed.
    gate = asyncio.Semaphore(_EXTRACTION_CONCURRENCY)

    async def extract(name: str, description: str):
        async with gate:
            try:
                return await get_llm_client().extract_attributes(f"{name}\n\n{description}")
            except Exception as exc:  # noqa: BLE001 — extraction failure must not drop the row
                return exc

    # Progress while the AI calls run (the screen shows "Processing… 4 of 10"):
    # total_rows is the number of rows being processed until the final tally.
    # Only this coroutine touches the session; the calls themselves don't.
    upload.total_rows = len(pending)
    upload.success_count = 0
    await db.commit()
    await set_tenant(db, organization_id)
    # The seller's own category label ("Men's Jewelry") goes with the text: the model chose without it before.
    tasks = [asyncio.ensure_future(extract(name, description + (f"\n\nSeller's category: {client_cat}" if client_cat else "")))
             for _, _, name, description, _, client_cat, *_ in pending]
    for done, finished in enumerate(asyncio.as_completed(tasks), start=1):
        await finished
        upload.success_count = done
        await db.commit()
        await set_tenant(db, organization_id)
    extracted = [task.result() for task in tasks]

    for (line_number, product, _name, _description, taxonomy_category, client_category, inventory, existing), attrs in zip(
        pending, extracted
    ):
        if isinstance(attrs, Exception):
            entries.append(
                {
                    "row": line_number,
                    "severity": "warning",
                    "message": f"Row {line_number}: product saved but attribute extraction failed: {attrs}",
                }
            )
        else:
            product.category = attrs["category"][0] if attrs.get("category") else None
            product.tags = attrs.get("tags") or None
            product.attributes = keep_client_phrase(product.attributes, attrs)
        # A category the client states outright beats the model's guess.
        if taxonomy_category:
            product.category = taxonomy_category
        if client_category:
            product.attributes = {**(product.attributes or {}), "client_category": client_category}

        if existing is None:
            db.add(product)
        if inventory:
            await db.flush()  # a new product needs its id first
            await save_inventory(db, product.id, uuid.UUID(organization_id), inventory)

    await db.flush()  # new products need their ids for their jobs
    await queue_catalog_reads(db, [product for _, product, *_ in pending])  # the first products' marketplaces read now

    upload.status = "completed"
    upload.total_rows = total_rows
    upload.success_count = total_rows - row_errors
    upload.error_count = row_errors
    if updated:
        entries.append({"row": 0, "severity": "info", "message": f"{updated} existing product(s) updated by SKU"})
    upload.errors = entries or None
    upload.completed_at = datetime.now(timezone.utc)
    await db.commit()

    # Sales uploaded before these SKUs existed get attached to them now.
    from app.tasks.sales import link_unmatched_sales

    await set_tenant(db, organization_id)
    await link_unmatched_sales(db, organization_id)
    await db.commit()

    if upload.success_count > 0:
        # §16 "Update triggers: catalog upload" — fired here, after rows
        # actually landed, not from the upload endpoint (which only knows
        # the upload was *accepted*, before the worker has run at all).
        # Imported here, not at module level: app.tasks.client_graph itself
        # imports app.worker, which imports THIS module — a module-level
        # import here would be a genuine circular dependency (hit for real
        # the first time app.main tried to load), not just an ordering
        # issue to fix by reshuffling worker.py's import list.
        from app.tasks.client_graph import build_client_graph_task

        build_client_graph_task.delay(organization_id)
        # Then the analysis of the new products: Google history, volume, social buzz, prices, matching and forecasts,
        # in one go instead of over the next day's schedules (app/pipeline.py).
        from app.pipeline import analysis_paused
        from app.tasks.onboarding import start_onboarding_run

        try:
            if await analysis_paused(db):
                # paused by the platform: nothing is started, and the client is told why instead of seeing nothing happen
                await set_tenant(db, organization_id)
                upload.errors = [*(upload.errors or []), {"row": 0, "severity": "warning", "message": "Your products were imported. The market analysis is paused by the platform for now, so it has not started. Use \"Analyse again\" on the catalog page once it is back."}]
                await db.commit()
            else:
                await start_onboarding_run(uuid.UUID(organization_id), "catalog_upload", upload_id=upload.id)
        except Exception:  # noqa: BLE001 — the products are imported: a broker or database hiccup starting the analysis must not fail the upload
            import logging

            logging.getLogger(__name__).exception("could not start the analysis for organization %s", organization_id)
            # and the client is told, not only the server log: it can be started by hand ("Analyse again")
            await set_tenant(db, organization_id)  # the last commit ended the tenant setting (row-level security matches nothing without it)
            upload.errors = [*(upload.errors or []), {"row": 0, "severity": "warning", "message": "Your products were imported, but the market analysis could not start. Use \"Analyse again\" on the catalog page."}]
            await db.commit()

    return {"success_count": upload.success_count, "error_count": row_errors}
