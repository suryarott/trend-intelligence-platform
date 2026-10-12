"""The worker: takes queued items from the store, fetches each page (app/fetcher.py), reads the rows (app/extract.py) and saves the outcome.
`workers` items are in flight at once across all sites; the fetcher keeps it to one at a time per site."""

from __future__ import annotations

import asyncio
import logging

from app.extract import build_url, extract_rows
from app.fetcher import Fetcher
from app.schemas import Options, Target
from app.store import Claimed, Store

logger = logging.getLogger(__name__)
IDLE_SECONDS = 0.5


class Worker:
    def __init__(self, store: Store, fetcher: Fetcher) -> None:
        self.store, self.fetcher = store, fetcher

    async def process(self, item: Claimed) -> None:
        try:
            target, options = Target.model_validate(item.spec["target"]), Options.model_validate(item.spec["options"])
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
