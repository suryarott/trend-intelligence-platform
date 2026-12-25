"""Celery tasks: tell the platform admins about the batch jobs.

check_batch_jobs  every 10 minutes. Reads the last 24 hours of job_runs (written by this app, the forecasting engine and the ingestion engine)
                  and keeps `admin_alerts` in step: a job that failed, a paid call that was skipped (budget, switch, missing key), a scheduled
                  job that has not started when it should have (app/batch_schedule.py). While a problem goes on there is ONE open alert
                  (its count and last-seen grow); it closes when the job next runs well. New alerts are emailed to the platform admins in one
                  message. Runs already reported are never reported again, even after an acknowledgement (they are older than the alert).
                  An alert still open and unacknowledged a day after its email is emailed again, once a day, until someone acts on it
                  (the Apify and DataForSEO outages of 2026-11 sat open for 13 days after one email). A run still "running" after
                  STUCK_AFTER_HOURS lost its worker (a deploy or a crash): it is closed as failed, so it is reported, not left running.
send_batch_summary  daily at 12:00 UTC (08:00 New York): what ran, what failed and what the paid calls cost, emailed and kept in the list.

The rules are in app/batch_alerts.py. If email is not configured or fails, the alerts stay in Admin Monitoring and the next check tries again
for six hours.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.batch_alerts import classify_run, missed_message, overdue_jobs, pilots_text, render_alerts_email, render_summary_email, summarize, summary_text
from app.batch_schedule import SCHEDULE
from app.config import settings
from app.db import fresh_worker_session
from app.email import EmailDeliveryError, EmailNotConfiguredError, app_url, send_email
from app.jobs import track_job
from app.models import AdminAlert, JobRun, Organization
from app.org_status import SUSPENDED
from app.worker import celery_app

logger = logging.getLogger(__name__)

WINDOW_HOURS = 24  # how far back runs are read each check; every alert key remembers what it has already counted
HISTORY_DAYS = 7  # alerts this old still stop the same runs from being reported again
EMAIL_RETRY_HOURS = 6
PILOT_NOTICE_DAYS = 7  # the daily summary names a pilot from this many days before its end
REMIND_HOURS = 24  # an open, unacknowledged alert is emailed again this long after its last email
# An alert that has not happened again for this long, or twice its job's cadence if that is longer, closes by itself. Some never see
# the "ok" run that closes the others: llm_daily_limit is not a job, a job taken off the schedule never runs, and a job switched off
# on purpose writes no row. On 2026-12-08 the first daily reminders still carried LLM-limit alerts last seen on 2026-11-19.
QUIET_HOURS = 72
STUCK_AFTER_HOURS = 6  # a run still "running" this long lost its worker; track_job still records the real end if it ever comes
STUCK_MESSAGE = f"did not finish within {STUCK_AFTER_HOURS} hours: its worker stopped (a deploy or a crash) or it hung"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@celery_app.task(name="app.tasks.batch_alerts.check_batch_jobs_task")
def check_batch_jobs_task() -> dict:
    return asyncio.run(_check())


@celery_app.task(name="app.tasks.batch_alerts.send_batch_summary_task")
def send_batch_summary_task() -> dict:
    return asyncio.run(_summary())


@asynccontextmanager
async def _platform_session():
    """A session on the cross-tenant role, on a connection of its own (this runs in a worker: a shared engine would be bound to another event loop)."""
    engine = create_async_engine(settings.database_url_platform_admin, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            yield db
    finally:
        await engine.dispose()


async def _admin_emails() -> list[str]:
    async with _platform_session() as db:
        rows = await db.execute(text(
            "SELECT u.email FROM users u JOIN roles r ON r.id = u.role_id "
            "WHERE r.name IN ('super_admin', 'platform_admin') AND u.status = 'active' ORDER BY u.email"))
        return [r[0] for r in rows if r[0]]


async def _analysis_spend() -> dict | None:
    """Upload analyses of the last 24 hours across all clients: how many and what they spent. None when it cannot be read."""
    try:
        async with _platform_session() as db:
            row = (await db.execute(text(
                "SELECT count(*), coalesce(sum(spent_usd), 0) FROM onboarding_runs WHERE created_at >= now() - interval '24 hours'"))).one()
            return {"runs": row[0], "spent_usd": float(row[1])}
    except Exception:  # noqa: BLE001 - the summary is still worth sending without it
        logger.exception("could not read the upload analyses' spend for the daily summary")
        return None


async def _ending_pilots(now: datetime) -> list[tuple[str, datetime]]:
    """(name, end) of each running pilot that ends within PILOT_NOTICE_DAYS or is already past its end. Empty when it cannot be read."""
    try:
        async with _platform_session() as db:
            rows = await db.execute(
                select(Organization.name, Organization.trial_ends_at).where(
                    Organization.plan == "pilot", Organization.billing_status == "none", Organization.status.notin_((SUSPENDED, "platform")),
                    Organization.trial_ends_at <= now + timedelta(days=PILOT_NOTICE_DAYS),
                ).order_by(Organization.trial_ends_at))
            return [(name, end) for name, end in rows]
    except Exception:  # noqa: BLE001 - the summary is still worth sending without it
        logger.exception("could not read the ending pilots for the daily summary")
        return []


async def _send(subject: str, html: str) -> bool:
    """True when the email went to at least one admin. Never raises."""
    try:
        recipients = await _admin_emails()
        if not recipients:
            logger.warning("batch alerts: no active platform admin to email")
            return False
        await send_email(recipients, subject, html)
        return True
    except EmailNotConfiguredError:
        logger.info("batch alerts: email is not configured; the alerts stay in Admin Monitoring")
    except EmailDeliveryError:
        logger.warning("batch alerts: the email was not delivered; the next check tries again", exc_info=True)
    except Exception:  # noqa: BLE001
        logger.exception("batch alerts: could not send the email")
    return False


def quiet_for(job_name: str | None) -> timedelta:
    """How long a failure or skip must not recur before its alert closes without an "ok" run."""
    cadence = SCHEDULE.get(job_name or "")
    return timedelta(hours=max(QUIET_HOURS, 2 * cadence.alert_after_hours if cadence else 0))


@track_job("check_batch_jobs")
async def _check() -> dict:
    now = datetime.now(timezone.utc)
    counts = {"created": 0, "updated": 0, "resolved": 0}
    async with fresh_worker_session() as db:
        # 0. runs whose worker died with them: 17 sat "running" for days on 2026-12-07 (detect_trends, score_opportunities)
        stuck = await db.execute(
            update(JobRun).where(JobRun.status == "running", JobRun.started_at < now - timedelta(hours=STUCK_AFTER_HOURS))
            .values(status="failed", finished_at=now, error_message=STUCK_MESSAGE)
        )
        counts["stuck_closed"] = stuck.rowcount or 0
        await db.commit()
        runs = (await db.execute(
            select(JobRun).where(JobRun.started_at >= now - timedelta(hours=WINDOW_HOURS), JobRun.status != "running").order_by(JobRun.started_at)
        )).scalars().all()
        last_started = {
            name: at for name, at in (await db.execute(
                select(JobRun.job_name, func.max(JobRun.started_at)).where(JobRun.started_at >= now - timedelta(days=30)).group_by(JobRun.job_name)
            )).all()
        }
        # Every alert still open, however old, as well as the recent ones: an open alert first seen over HISTORY_DAYS ago was left
        # out, so the job's next failure added a second open row for the same key and the unique index failed the whole check,
        # every 10 minutes from 2026-11-16 (US) and 11-18 (India) until 11-20: no alert was sent or closed meanwhile.
        history = (await db.execute(
            select(AdminAlert).where(
                AdminAlert.kind != "daily_summary",
                or_(
                    AdminAlert.first_seen_at >= now - timedelta(days=HISTORY_DAYS),
                    and_(AdminAlert.acknowledged_at.is_(None), AdminAlert.resolved_at.is_(None)),
                ),
            )
        )).scalars().all()
        handled_until: dict[str, datetime] = {}  # alert_key -> the newest run already reported under it
        for a in history:
            handled_until[a.alert_key] = max(handled_until.get(a.alert_key, EPOCH), a.last_seen_at)
        open_rows = {a.alert_key: a for a in history if a.acknowledged_at is None and a.resolved_at is None}

        # 1. open alerts whose job has since run well close themselves
        newest_ok: dict[str, datetime] = {}
        for r in runs:
            if r.status == "ok" and classify_run(r.status, r.error_message, r.result_json) is None:
                newest_ok[r.job_name] = r.started_at
        for key, row in list(open_rows.items()):
            if row.kind == "job_missed":
                recovered = last_started.get(row.job_name or "", EPOCH) > row.first_seen_at
            else:
                recovered = newest_ok.get(row.job_name or "", EPOCH) > row.last_seen_at or row.last_seen_at < now - quiet_for(row.job_name)
            if recovered:
                row.resolved_at = now
                del open_rows[key]
                counts["resolved"] += 1

        # 2. failures and skipped paid calls in the runs not yet reported
        problems: dict[str, list[tuple[str, str, JobRun]]] = {}
        for r in runs:
            verdict = classify_run(r.status, r.error_message, r.result_json)
            if verdict:
                problems.setdefault(f"{verdict[0]}:{r.job_name}", []).append((verdict[0], verdict[1], r))
        for key, items in problems.items():
            fresh = [i for i in items if i[2].started_at > handled_until.get(key, EPOCH)]
            if not fresh:
                continue
            kind, message, _ = fresh[-1]
            if key in open_rows:
                row = open_rows[key]
                row.count += len(fresh)
                row.last_seen_at, row.message = fresh[-1][2].started_at, message
                counts["updated"] += 1
            else:
                db.add(AdminAlert(kind=kind, alert_key=key, job_name=fresh[-1][2].job_name, message=message, count=len(fresh),
                                  first_seen_at=fresh[0][2].started_at, last_seen_at=fresh[-1][2].started_at))
                counts["created"] += 1

        # 3. scheduled jobs that have not started when they should have
        for job, hours in overdue_jobs(now, last_started):
            key = f"job_missed:{job}"
            if key in open_rows:
                open_rows[key].message, open_rows[key].last_seen_at = missed_message(job, hours), now
            elif handled_until.get(key, EPOCH) <= last_started[job]:  # not already reported (and acknowledged) for this same silence
                db.add(AdminAlert(kind="job_missed", alert_key=key, job_name=job, message=missed_message(job, hours), first_seen_at=now, last_seen_at=now))
                counts["created"] += 1
        await db.commit()

        # 4. email what is new, once: open alerts nobody has been emailed about, seen within the last few hours; and, once a day, every
        #    alert still open that nobody has acknowledged
        pending = (await db.execute(
            select(AdminAlert).where(
                AdminAlert.kind != "daily_summary", AdminAlert.acknowledged_at.is_(None), AdminAlert.resolved_at.is_(None),
                or_(
                    and_(AdminAlert.emailed_at.is_(None), AdminAlert.last_seen_at >= now - timedelta(hours=EMAIL_RETRY_HOURS)),
                    AdminAlert.emailed_at <= now - timedelta(hours=REMIND_HOURS),
                ),
            ).order_by(AdminAlert.first_seen_at)
        )).scalars().all()
        emailed = False
        if pending:
            still_open = sum(a.emailed_at is not None for a in pending)
            subject = f"[Nexsys] Batch job alert: {pending[0].job_name}" if len(pending) == 1 else f"[Nexsys] {len(pending)} batch job alerts"
            if still_open:
                subject = subject.replace("[Nexsys] ", "[Nexsys] Still open: ", 1) if still_open == len(pending) else f"{subject} ({still_open} still open)"
            emailed = await _send(subject, render_alerts_email(
                [{"kind": a.kind, "job_name": a.job_name, "message": a.message, "count": a.count} for a in pending], app_url("/admin/monitoring")))
            if emailed:
                for a in pending:
                    a.emailed_at = now
                await db.commit()
    return {"runs_checked": len(runs), **counts, "alerts_emailed": len(pending) if emailed else 0}


@track_job("send_batch_summary")
async def _summary() -> dict:
    now = datetime.now(timezone.utc)
    key = f"daily_summary:{now.date().isoformat()}"
    async with fresh_worker_session() as db:
        if await db.scalar(select(AdminAlert.id).where(AdminAlert.alert_key == key)):
            return {"skipped": "already sent today"}
        runs = (await db.execute(
            select(JobRun.job_name, JobRun.status, JobRun.result_json).where(JobRun.started_at >= now - timedelta(hours=24), JobRun.status != "running")
        )).all()
        open_count = await db.scalar(
            select(func.count()).select_from(AdminAlert).where(AdminAlert.kind != "daily_summary", AdminAlert.acknowledged_at.is_(None), AdminAlert.resolved_at.is_(None))
        ) or 0
        summary = summarize([(r[0], r[1], r[2]) for r in runs])
        analyses = await _analysis_spend()
        sent = await _send("[Nexsys] Batch jobs: the last 24 hours", render_summary_email(summary, analyses, open_count, app_url("/admin/monitoring"),
                           pilots=pilots_text(await _ending_pilots(now), now)))
        db.add(AdminAlert(
            kind="daily_summary", alert_key=key, message=summary_text(summary, analyses), details={"summary": summary, "analyses": analyses, "open_alerts": open_count},
            first_seen_at=now, last_seen_at=now, acknowledged_at=now, emailed_at=now if sent else None,
        ))
        await db.commit()
    return {"runs": summary["runs"], "failed": summary["failed"], "cost_usd": summary["cost_usd"], "emailed": sent}
