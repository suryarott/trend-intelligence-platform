"""Save every product's weekly forecast and restock recommendation: the record that is later scored against what
actually happened (app/outcome_ledger.py), and the Scorecard on the Accuracy screen.

Runs each Monday (app/worker.py). For every active organization and every product with enough sales history, the next
12 weeks are saved under that Monday's date; running it again the same day replaces them. Each product's current restock
recommendation is saved too (the first run of a day stands). Everything is computed from data already held, so it costs
nothing and calls nothing outside. Scoring is app/tasks/outcomes.py.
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
from app.outcome_ledger import save_recommendation_snapshots
from app.product_forecasts import forecast_product, launch_forecast, load_inputs, load_search_series, save_weekly_forecast, today_utc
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
    saved_products = skipped = failed = snapshots = early_saved = launch_saved = 0
    for org_id in org_ids:
        try:
            async with fresh_worker_session() as db:
                await set_tenant(db, org_id)
                products = (await db.execute(select(Product).where(Product.status != WATCH_STATUS))).scalars().all()
                ids = [p.id for p in products]
                by_id = {p.id: p for p in products}
                rows, stockouts = await load_inputs(db, ids)
                search = await load_search_series(db, products)  # for the search-seasons method (df-2)
                forecasts = {}
                for product_id in ids:
                    result = forecast_product(rows, stockouts, product_id, today, search=search)
                    forecasts[product_id] = result
                    if result["state"] == "ready":
                        await save_weekly_forecast(db, uuid.UUID(str(org_id)), product_id, result, made_on)
                        saved_products += 1
                    elif result.get("early"):
                        # A product with 3-11 weeks: its rough early read is saved too (basis 'early'), so its real
                        # accuracy is measured as the weeks pass.
                        await save_weekly_forecast(db, uuid.UUID(str(org_id)), product_id, {**result["early"], "state": "ready"}, made_on)
                        early_saved += 1
                    elif result["state"] == "insufficient" and (launch := await launch_forecast(db, by_id[product_id], today)):
                        # A new product with a launch date: its look-alike launch forecast (basis 'launch'), saved every
                        # Monday from before the launch, so how far ahead it can be trusted is measured.
                        await save_weekly_forecast(db, uuid.UUID(str(org_id)), product_id, {**launch, "state": "ready"}, made_on)
                        launch_saved += 1
                    else:
                        skipped += 1
                snapshots += await save_recommendation_snapshots(db, uuid.UUID(str(org_id)), made_on, forecasts)
                await db.commit()
        except Exception:  # noqa: BLE001 — one organization's failure isolated
            logger.exception("forecast snapshot failed for organization %s", org_id)
            failed += 1
    return {
        "products_saved": saved_products, "early_reads_saved": early_saved, "launch_forecasts_saved": launch_saved, "products_skipped": skipped, "recommendations_saved": snapshots,
        "organizations_failed": failed, "made_on": made_on.isoformat(),
    }
