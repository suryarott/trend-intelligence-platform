"""The worker: takes queued items from the store, fetches each page (app/fetcher.py), reads the rows (app/extract.py) and saves the outcome.
`workers` items are in flight at once across all sites; the fetcher keeps it to one at a time per site. An item of a paid-source job
(Walmart, Target) is handed to Apify instead (app/apify.py), with no proxy and no pacing of ours."""

from __future__ import annotations

import asyncio
import logging

from app import apify
from app.config import settings
from app.extract import build_url, extract_rows
from app.fetcher import Fetcher
from app.schemas import Options, Target
from app.store import Claimed, Store

logger = logging.getLogger(__name__)
IDLE_SECONDS = 0.5


class Worker:
    def __init__(self, store: Store, fetcher: Fetcher) -> None:
        self.store, self.fetcher = store, fetcher

    async def process_source(self, item: Claimed, target: Target) -> None:
        source = apify.SOURCES[target.source]
        products = min(target.max_rows or settings.apify_items_per_page, settings.apify_max_items_per_page)
        try:
            if self.store.job_cost(item.job_id) + source.worst_case(products) > settings.apify_max_usd_per_job:
                raise apify.Refused(f"This job has reached its spending limit of ${settings.apify_max_usd_per_job:.2f}, so this item was not run.")
            result = await apify.run(source, source.build(item.keyword, item.url, products), products)
            rows = [row for row in (source.row(product) for product in result.items) if row]
            self.store.finish_item(item.id, item.job_id, ok=True, http_status=None, proxy="apify", rows=rows, attempts=1, cost_usd=result.cost,
                                   error=None if rows else f"{source.label} returned no products for this.")
        except (apify.Refused, apify.RunFailed) as exc:
            self.store.finish_item(item.id, item.job_id, ok=False, http_status=None, proxy="apify" if exc.cost else None, error=str(exc), rows=None,
                                   attempts=1 if exc.cost else 0, cost_usd=exc.cost)

    async def process(self, item: Claimed) -> None:
        try:
            target, options = Target.model_validate(item.spec["target"]), Options.model_validate(item.spec["options"])
            if target.source:
                return await self.process_source(item, target)
            url = item.url or build_url(target.url_template or "", item.keyword or "")
            outcome = await self.fetcher.fetch(
                url, use_proxy=options.use_proxy, delay=options.delay_seconds, max_attempts=options.max_attempts, timeout=options.timeout_seconds
            )
            if not outcome.ok:
                self.store.finish_item(item.id, item.job_id, ok=False, http_status=outcome.status, proxy=outcome.proxy, error=outcome.error,
                                       rows=None, attempts=outcome.attempts)
                return
            rows = await asyncio.to_thread(extract_rows, outcome.page, target.fields(), target.row_selector, target.max_rows)
            self.store.finish_item(item.id, item.job_id, ok=True, http_status=outcome.status, proxy=outcome.proxy,
                                   error=None if rows else "the page was fetched but no rows matched the selectors", rows=rows, attempts=outcome.attempts)
        except Exception as exc:  # noqa: BLE001 — one item's failure must never stop the worker
            logger.exception("item %s of job %s failed", item.id, item.job_id)
            self.store.finish_item(item.id, item.job_id, ok=False, http_status=None, proxy=None, error=f"internal error: {type(exc).__name__}",
                                   rows=None, attempts=0)

    async def _loop(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            item = self.store.claim_next()
            if item is None:
                await asyncio.sleep(IDLE_SECONDS)
                continue
            await self.process(item)

    async def run(self, stop: asyncio.Event, workers: int) -> None:
        await asyncio.gather(*(self._loop(stop) for _ in range(max(1, workers))))
