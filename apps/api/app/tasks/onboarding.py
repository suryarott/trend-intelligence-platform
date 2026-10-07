"""Celery task: the analysis that runs when a client uploads their products (app/pipeline.py), and the function that starts it.

`start_onboarding_run` creates the run record (None when one is already running for the organization) and queues the task.
It is called when a catalogue upload has landed (app/tasks/catalog.py) and from POST /pipeline/run.
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from app.config import settings
from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.pipeline import RunRefused, create_run, run_pipeline
from app.worker import celery_app


@celery_app.task(name="app.tasks.onboarding.run_onboarding_pipeline_task")
def run_onboarding_pipeline_task(organization_id: str, run_id: str) -> dict:
    return asyncio.run(_run(uuid.UUID(organization_id), uuid.UUID(run_id)))


@track_job("onboarding_pipeline")
async def _run(organization_id: uuid.UUID, run_id: uuid.UUID) -> dict:
    return await run_pipeline(organization_id, run_id)


async def start_onboarding_run(
    organization_id: uuid.UUID, trigger: str, upload_id: uuid.UUID | None = None, user_id: uuid.UUID | None = None,
) -> uuid.UUID | None:
    """Creates the run and queues it. None when the pipeline is switched off, a run is already going, or a limit has been reached."""
    if not settings.onboarding_pipeline_enabled:
        return None
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)
        try:
            run = await create_run(db, organization_id, trigger, upload_id, user_id)
        except RunRefused as refused:
            logging.getLogger(__name__).info("analysis not started for %s: %s", organization_id, refused.message)
            return None
        run_id = run.id
        await db.commit()
    run_onboarding_pipeline_task.delay(str(organization_id), str(run_id))
    return run_id
