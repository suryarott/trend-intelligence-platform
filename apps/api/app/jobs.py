"""§27.23 Admin Monitoring's data source — `track_job()` wraps each
scheduled task's async implementation (not the sync Celery entrypoint:
these bodies already run inside the entrypoint's own `asyncio.run()`, and
nesting a second `asyncio.run()` for tracking writes would break that),
recording a `job_runs` row before and after every real invocation.

Applied to the top-level orchestration function per named job in §32's
table — not every helper function inside a task module, and not the
per-org event-driven variants that fire far more often than the
wireframe's "detect_trends · 10m ago · OK · 4m" rows are meant to reflect
(e.g. build_client_graph_task's own per-org call isn't wrapped; only the
scheduled rebuild-all entrypoint is).
"""

from __future__ import annotations

import functools
import time
import traceback
from datetime import datetime, timezone

from sqlalchemy import update

from app.db import fresh_worker_session
from app.models import JobRun


def track_job(job_name: str):
    def decorator(async_fn):
        @functools.wraps(async_fn)
        async def wrapper(*args, **kwargs):
            async with fresh_worker_session() as db:
                run = JobRun(job_name=job_name, status="running")
                db.add(run)
                await db.commit()
                run_id = run.id

            start = time.monotonic()
            try:
                result = await async_fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 — recorded, then re-raised so Celery's own retry/failure handling still sees it
                async with fresh_worker_session() as db:
                    await db.execute(
                        update(JobRun)
                        .where(JobRun.id == run_id)
                        .values(
                            status="failed",
                            finished_at=datetime.now(timezone.utc),
                            duration_seconds=time.monotonic() - start,
                            # Truncated — this is a monitoring-panel excerpt
                            # (§27.23: "ERROR panel: stack trace excerpt"),
                            # not a full log store.
                            error_message=traceback.format_exc()[-4000:],
                        )
                    )
                    await db.commit()
                raise
            else:
                async with fresh_worker_session() as db:
                    await db.execute(
                        update(JobRun)
                        .where(JobRun.id == run_id)
                        .values(
                            status="ok",
                            finished_at=datetime.now(timezone.utc),
                            duration_seconds=time.monotonic() - start,
                            result_json=result if isinstance(result, dict) else None,
                        )
                    )
                    await db.commit()
                return result

        return wrapper

    return decorator
