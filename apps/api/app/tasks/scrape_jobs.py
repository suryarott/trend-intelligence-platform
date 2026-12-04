"""Moving on-demand scrape jobs (app/scrape_jobs.py queues them) through the product scraper, every 15 seconds:

  queued -> sent    posted to the scraper's job API (app/connectors/scraper_jobs.py); a busy scraper is asked again next run
  sent   -> done    the scraper published it: the ingestion engine loads scrape/ondemand/job=<id>/ into the snapshot tables
                    (its app.tasks.load_ondemand_job, the daily search feed's mappers), and the product page shows the results
  any    -> failed  the scraper refused or failed it, or it took longer than QUEUED_FOR / SENT_FOR

Rows are locked while they move (SKIP LOCKED), so a run that overlaps the next one never handles a job twice. Posting and loading
are idempotent on both sides anyway.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.connectors.scraper_jobs import ScraperBusy, ScraperRefused, job_status, post_job
from app.db import fresh_worker_session, set_tenant
from app.engines import EngineError, call_engine
from app.models import ScrapeJob
from app.org_status import active_organization_ids
from app.scrape_jobs import ACTIVE, configured
from app.worker import celery_app

logger = logging.getLogger(__name__)

QUEUED_FOR = timedelta(minutes=10)  # the scraper did not take it in this time
SENT_FOR = timedelta(minutes=30)  # page 1 on every site of a market takes a few minutes; this means it is stuck
LOAD_TIMEOUT = 60.0
SCRAPER_DONE = ("done", "partial")


def _fail(job: ScrapeJob, error: str) -> str:
    job.status, job.error, job.finished_at = "failed", error[:500], datetime.now(timezone.utc)
    return "failed"


async def send(client: httpx.AsyncClient, job: ScrapeJob, now: datetime) -> str:
    """A queued job posted to the scraper. Returns its status afterwards."""
    try:
        await post_job(client, str(job.id), job.market, job.phrase)
    except ScraperRefused as exc:
        return _fail(job, str(exc))
    except ScraperBusy as exc:
        if now - job.created_at > QUEUED_FOR:
            return _fail(job, f"the scraper did not take the job: {exc}")
        return job.status
    job.status, job.sent_at = "sent", now
    return job.status


async def load(job_id: str) -> dict:
    """The ingestion engine's load of the published job (apps/ingestion-engine app/tasks.py load_ondemand_job)."""
    return await call_engine("ingestion", "app.tasks.load_ondemand_job", {"job_id": job_id}, timeout=LOAD_TIMEOUT)


async def check(client: httpx.AsyncClient, job: ScrapeJob, now: datetime) -> str:
    """A sent job's progress on the scraper, loaded once published. Returns its status afterwards."""
    try:
        remote = await job_status(client, str(job.id))
    except ScraperRefused as exc:
        return _fail(job, str(exc))
    except ScraperBusy:
        remote = {"status": "unknown"}
    if remote is None:
        return _fail(job, "the scraper has no such job")
    if remote["status"] == "failed":
        return _fail(job, f"the scraper read no site: {remote.get('error') or ''}")
    if remote["status"] in SCRAPER_DONE:
        try:
            loaded = await load(str(job.id))
        except EngineError as exc:
            return _fail(job, f"loading the results failed: {exc}")
        if loaded.get("status") == "ok":
            job.status, job.finished_at = "done", now
            return job.status
        if loaded.get("status") != "not_complete":  # switched off, or a part that does not match its checksum
            return _fail(job, f"the results were not loaded: {loaded}")
    if now - (job.sent_at or job.created_at) > SENT_FOR:
        return _fail(job, f"the scraper did not finish within {int(SENT_FOR.total_seconds() // 60)} minutes")
    return job.status


async def advance_org(client: httpx.AsyncClient, organization_id) -> dict[str, int]:
    """Every active job of one organisation moved one step. Returns {status: count} afterwards."""
    counts: dict[str, int] = {}
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        jobs = (await db.execute(
            select(ScrapeJob).where(ScrapeJob.status.in_(ACTIVE)).order_by(ScrapeJob.created_at).with_for_update(skip_locked=True)
        )).scalars().all()
        for job in jobs:
            now = datetime.now(timezone.utc)
            state = await (send(client, job, now) if job.status == "queued" else check(client, job, now))
            counts[state] = counts.get(state, 0) + 1
        await db.commit()
    return counts


async def advance_all() -> dict:
    if not configured():
        return {"skipped": "SCRAPER_JOBS_URL or SCRAPER_JOBS_SECRET is not set"}
    async with fresh_worker_session() as db:
        org_ids = (await db.execute(active_organization_ids())).scalars().all()
    totals: dict[str, int] = {}
    async with httpx.AsyncClient() as client:
        for org_id in org_ids:
            for state, n in (await advance_org(client, org_id)).items():
                totals[state] = totals.get(state, 0) + n
    if totals:
        logger.info("scrape jobs: %s", totals)
    return totals


@celery_app.task(name="app.tasks.scrape_jobs.advance_scrape_jobs_task")
def advance_scrape_jobs_task() -> dict:
    return asyncio.run(advance_all())
