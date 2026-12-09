"""Collector runs in Admin -> Monitoring (the shared job_runs table that
apps/api's track_job() and the forecasting engine already write to).

Before this, a source enabled in Admin -> Sources but missing credentials
(or whose API rejected us) skipped silently: Monitoring showed nothing and
nothing reached S3, with the reason only in container logs.

One row per run that did something or could not. A plain skip (source off
in .env or in Admin -> Sources) writes nothing, so the every-30-minute
schedules of disabled sources don't flood the table. Missing credentials,
exceptions, and runs where every request failed are `failed`, which is
what the Jobs Failing card counts.
"""

from __future__ import annotations

import json
import logging
import time
import traceback
import uuid
from datetime import datetime, timezone

from app.db import job_runs, session

logger = logging.getLogger(__name__)

# The reasons tasks.py attaches when an admin switched a source (Admin -> Sources) or a paid collector (an Admin switch) off on
# purpose: no row, so no alert. Before 2026-12-08 the second was recorded as a failed run, and India's Meta ads, switched off,
# raised a "Paid call skipped" every day.
DISABLED_IN_ADMIN_REASON = "disabled in Admin -> Sources"
SWITCHED_OFF_IN_ADMIN_REASON = "switched off in Admin"


def _outcome(result) -> tuple[bool, str | None]:
    """(write a row?, error text if the run failed)."""
    if not isinstance(result, dict):
        return True, None
    if result.get("skipped_disabled"):
        reason = result.get("reason")
        if reason in (None, DISABLED_IN_ADMIN_REASON, SWITCHED_OFF_IN_ADMIN_REASON):
            return False, None  # flag off in .env, or switched off on purpose
        return True, reason  # enabled but can't run, e.g. missing credentials

    nested = [v for v in result.values() if isinstance(v, dict)]
    if nested and all(v.get("skipped_disabled") for v in nested):
        return False, None  # Apify with every platform switched off in Admin

    failures: list[str] = []
    broken: list[str] = []  # a whole source or platform gave nothing usable: failed even when another part inserted rows
    inserted = 0
    # Top level, plus one level down for Apify's {platform: {...}} results.
    for part in (result, *nested):
        for key, value in part.items():
            if key == "broken" and value:
                broken.extend(str(v) for v in value) if isinstance(value, list) else broken.append(str(value))
            elif key.startswith("failed") and value:
                failures.extend(str(v) for v in value) if isinstance(value, list) else failures.append(str(value))
            elif key.startswith("inserted") and isinstance(value, int):
                inserted += value
    # ponytail: partial failure (some rows inserted, some requests failed)
    # stays `ok`, details in result_json. Make it `failed` if that proves too quiet.
    if broken:
        return True, "; ".join(broken + failures)
    return True, "; ".join(failures) if failures and not inserted else None


async def _record(job_name: str, started: datetime, t0: float, status: str, error: str | None, result=None) -> None:
    try:
        async with session() as db:
            await db.execute(
                # id generated here: app_ingestion can INSERT but not SELECT, and
                # letting the database generate it makes SQLAlchemy add RETURNING id.
                job_runs.insert().values(
                    id=uuid.uuid4(),
                    job_name=job_name,
                    started_at=started,
                    finished_at=datetime.now(timezone.utc),
                    status=status,
                    duration_seconds=time.monotonic() - t0,
                    error_message=error[-4000:] if error else None,
                    result_json=json.loads(json.dumps(result, default=str)) if isinstance(result, dict) else None,
                )
            )
            await db.commit()
    except Exception:  # noqa: BLE001 — monitoring must never break collection
        logger.exception("could not record job run %s", job_name)


async def track_run(job_name: str, work) -> dict:
    """Awaits the collector coroutine `work` and records the outcome."""
    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    try:
        result = await work
    except Exception:
        await _record(job_name, started, t0, "failed", traceback.format_exc())
        raise
    record, error = _outcome(result)
    if record:
        await _record(job_name, started, t0, "failed" if error else "ok", error, result)
    return result
