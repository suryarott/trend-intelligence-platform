"""Celery task: send_scheduled_reports (§32, §27.14) — "Per client cadence
(default weekly) -> Opportunities in period -> Render report -> PDF/HTML
report, email sent."

Only 'weekly' cadence is acted on (ScheduledReport.cadence's other
possible values aren't interpreted yet — see that column's comment).
`format` is honestly 'html': no PDF-rendering library is wired, so the
"PDF/HTML" in the job's own description is read as "HTML, not PDF, this
sprint" rather than faked. Email delivery is real as of 2026-09-24 (via
Resend, app/email.py) once configured — the report is genuinely rendered
and stored either way; `email_status` reflects whichever actually
happened, same honest-outcome pattern as app/tasks/alerts.py.
"""

from __future__ import annotations

import asyncio
import html
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db import fresh_worker_session, set_tenant
from app.email import EmailDeliveryError, EmailNotConfiguredError, org_notification_recipients, send_email
from app.jobs import track_job
from app.models import GeneratedReport, Opportunity, ScheduledReport, Trend, TrendRelevanceScore
from app.org_status import active_organization_ids
from app.worker import celery_app

_PERIOD_DAYS = 7


@celery_app.task(name="app.tasks.reports.send_scheduled_reports_task")
def send_scheduled_reports_task() -> dict:
    return asyncio.run(_send_all())


@track_job("send_scheduled_reports")
async def _send_all() -> dict:
    now = datetime.now(timezone.utc)
    async with fresh_worker_session() as db:
        schedules = (
            (await db.execute(select(ScheduledReport).where(
                ScheduledReport.active.is_(True), ScheduledReport.organization_id.in_(active_organization_ids())
            ))).scalars().all()
        )

    sent, skipped = 0, 0
    for schedule in schedules:
        # Weekly cadence, due once >=6 days since the last send (or never
        # sent) AND today matches the configured day_of_week — "Per client
        # cadence" read literally: a schedule set for Mondays only fires
        # on a Monday run of this job, not "whenever 7 days have passed".
        due_by_day = now.weekday() == schedule.day_of_week
        due_by_recency = schedule.last_sent_at is None or (now - schedule.last_sent_at) >= timedelta(days=6)
        if schedule.cadence != "weekly" or not (due_by_day and due_by_recency):
            skipped += 1
            continue
        await _generate_and_record(schedule.organization_id, schedule.id)
        async with fresh_worker_session() as db:
            await set_tenant(db, str(schedule.organization_id))
            row = await db.get(ScheduledReport, schedule.id)
            row.last_sent_at = now
            await db.commit()
        sent += 1

    return {"schedules": len(schedules), "sent": sent, "skipped_not_due": skipped}


async def generate_report_now(organization_id: uuid.UUID | str) -> GeneratedReport:
    """§27.14's on-demand path — a client generating a report without
    waiting for the next scheduled cycle (POST /reports/generate). Shares
    the exact same rendering as the scheduled job; the only difference is
    what triggered it.
    """
    return await _generate_and_record(organization_id, scheduled_report_id=None)


async def _generate_and_record(organization_id: uuid.UUID | str, scheduled_report_id: uuid.UUID | None) -> GeneratedReport:
    org_uuid = organization_id if isinstance(organization_id, uuid.UUID) else uuid.UUID(str(organization_id))
    period_end = datetime.now(timezone.utc)
    period_start = period_end - timedelta(days=_PERIOD_DAYS)

    async with fresh_worker_session() as db:
        await set_tenant(db, str(org_uuid))
        rows = (
            await db.execute(
                select(Opportunity, Trend.name, TrendRelevanceScore.opportunity, TrendRelevanceScore.confidence)
                .join(Trend, Trend.id == Opportunity.trend_id)
                .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
                .where(Opportunity.created_at >= period_start, Opportunity.status.not_in(("dismissed", "expired")))
                .order_by(TrendRelevanceScore.opportunity.desc())
            )
        ).all()

        content = _render_html(period_start, period_end, rows)
        email_status = await _send_report_email(db, org_uuid, content)
        report = GeneratedReport(
            organization_id=org_uuid,
            scheduled_report_id=scheduled_report_id,
            period_start=period_start,
            period_end=period_end,
            format="html",
            content=content,
            email_status=email_status,
        )
        db.add(report)
        await db.commit()
        return report


async def _send_report_email(db, organization_id: uuid.UUID, content: str) -> str:
    """Returns 'sent' or 'failed' — never raises, same "one bad delivery
    doesn't block the rest of the pipeline" convention as
    app/tasks/alerts.py's webhook branch.
    """
    recipients = await org_notification_recipients(db, organization_id)
    if not recipients:
        return "failed"
    try:
        await send_email(recipients, subject="Your Trend Intelligence Digest", html=content)
        return "sent"
    except (EmailNotConfiguredError, EmailDeliveryError):
        return "failed"


def _render_html(period_start: datetime, period_end: datetime, rows: list) -> str:
    if not rows:
        body = "<p>No new opportunities in this period.</p>"
    else:
        items = "".join(
            f"<li><strong>{html.escape(trend_name)}</strong> — "
            f"{opp.action.replace('_', ' ')} "
            f"(Opportunity {round(opportunity_score) if opportunity_score is not None else '—'}, "
            f"Confidence {round(confidence_score) if confidence_score is not None else '—'})</li>"
            for opp, trend_name, opportunity_score, confidence_score in rows
        )
        body = f"<ul>{items}</ul>"

    return (
        f"<h1>Trend Intelligence Digest</h1>"
        f"<p>{period_start.date().isoformat()} – {period_end.date().isoformat()}</p>"
        f"{body}"
    )
