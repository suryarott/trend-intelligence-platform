"""Sprint 14 (docs/FORECASTING_ENGINE_PLAN.md) — `track_job()`, a
near-duplicate of apps/api's app/jobs.py::track_job(), not an import of
it: this service deliberately never imports apps/api's ORM/session code
(app/db.py's own "no coupling" docstring), so the decorator has to be
re-implemented against this service's own Core `job_runs` Table and
`session()` context manager instead of apps/api's JobRun ORM class and
fresh_worker_session(). Same behavior otherwise — a row before and after
every real invocation, status/duration/error captured the same way — so
Admin Monitoring's existing query (one row per job_name, most recent
first) treats a row from either service identically.
"""

from __future__ import annotations

import functools
import time
import traceback
from datetime import datetime, timezone

from app.db import job_runs, session


def track_job(job_name: str):
    def decorator(async_fn):
        @functools.wraps(async_fn)
        async def wrapper(*args, **kwargs):
            async with session() as db:
                result = await db.execute(
                    job_runs.insert().values(job_name=job_name, status="running").returning(job_runs.c.id)
                )
                run_id = result.scalar_one()
                await db.commit()

            start = time.monotonic()
            try:
                job_result = await async_fn(*args, **kwargs)
            except Exception:  # noqa: BLE001 — recorded, then re-raised so Celery's own failure handling still sees it
                async with session() as db:
                    await db.execute(
                        job_runs.update()
                        .where(job_runs.c.id == run_id)
                        .values(
                            status="failed",
                            finished_at=datetime.now(timezone.utc),
                            duration_seconds=time.monotonic() - start,
                            # Truncated — a monitoring-panel excerpt, same
                            # bound as apps/api's own track_job().
                            error_message=traceback.format_exc()[-4000:],
                        )
                    )
                    await db.commit()
                raise
            else:
                async with session() as db:
                    await db.execute(
                        job_runs.update()
                        .where(job_runs.c.id == run_id)
                        .values(
                            status="ok",
                            finished_at=datetime.now(timezone.utc),
                            duration_seconds=time.monotonic() - start,
                            result_json=job_result if isinstance(job_result, dict) else None,
                        )
                    )
                    await db.commit()
                return job_result

        return wrapper

    return decorator
