"""Save every product's weekly forecast, so a week can later be compared with what actually sold.

Runs each Monday (app/worker.py). For every active organization and every product with enough sales history, the next
12 weeks are saved under that Monday's date; running it again the same day replaces them. The forecast is computed
from the sales data as it is, so it costs nothing and calls nothing outside. The comparison itself is
app/product_forecasts.py::reconcile and the Accuracy screen.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import timedelta

from sqlalchemy import select

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.market_watchlist import WATCH_STATUS
from app.models import Product
from app.org_status import active_organization_ids
from app.product_forecasts import forecast_product, load_inputs, save_weekly_forecast, today_utc
from app.worker import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.forecasting.snapshot_forecasts_task")
def snapshot_forecasts_task() -> dict:
    return asyncio.run(snapshot_forecasts())


@track_job("snapshot_forecasts")
async def snapshot_forecasts() -> dict:
    today = today_utc()
    made_on = today - timedelta(days=today.weekday())  # this Monday
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    saved_products = skipped = failed = 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                ids = list((await db.execute(select(Product.id).where(Product.status != WATCH_STATUS))).scalars().all())
                rows, stockouts = await load_inputs(db, ids)
                for product_id in ids:
                    result = forecast_product(rows, stockouts, product_id, today)
                    if result["state"] == "ready":
                        await save_weekly_forecast(db, uuid.UUID(str(org_id)), product_id, result, made_on)
                        saved_products += 1
                    else:
                        skipped += 1
                await db.commit()
        except Exception:  # noqa: BLE001 — one organization's failure isolated
            logger.exception("forecast snapshot failed for organization %s", org_id)
            failed += 1
    return {"products_saved": saved_products, "products_skipped": skipped, "organizations_failed": failed, "made_on": made_on.isoformat()}
