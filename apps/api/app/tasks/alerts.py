"""Celery task: evaluate_alerts (§27.13, BR-008). Checks every active
alert_rule against every org's current opportunities and dispatches
(records) a notification when a threshold is crossed.

BR-008, verbatim: "An alert fires when an opportunity's score crosses a
client-defined threshold AND the client has not already dismissed that
opportunity." Both halves are checked explicitly below, not just the
threshold.

Idempotency: migration 0012's UNIQUE(alert_rule_id, opportunity_id) on
alert_history means the same rule can never fire twice for the same
opportunity, across any number of evaluate_alerts runs — enforced at the
DB level, not just by an in-memory check that a retry or concurrent run
could race past.

Dispatch is real for both channels as of 2026-09-24: webhook delivers via
a genuine HTTP POST when a rule has a webhook_url; email sends for real
via Resend (app/email.py) once RESEND_API_KEY/EMAIL_FROM_ADDRESS are
configured, honestly recorded as 'failed' with the reason otherwise (not
faked as sent) — same pattern as every other integration in this
codebase. Either way the row is written — "appears in Alert history" is
about the notification being recorded, not about delivery succeeding.
"""

from __future__ import annotations

import asyncio
import html
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import fresh_worker_session, set_tenant
from app.email import EmailDeliveryError, EmailNotConfiguredError, org_notification_recipients, send_email
from app.jobs import track_job
from app.org_status import active_organization_ids
from app.models import AlertHistory, AlertRule, Opportunity, Organization, Trend, TrendRelevanceScore
from app.webhook_safety import webhook_url_problem
from app.worker import celery_app


@celery_app.task(name="app.tasks.alerts.evaluate_alerts_task")
def evaluate_alerts_task() -> dict:
    return asyncio.run(_evaluate_all_orgs())


@track_job("evaluate_alerts")
async def _evaluate_all_orgs() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(active_organization_ids())).scalars().all()]

    results, failed = {}, 0
    for org_id in org_ids:
        try:
            results[org_id] = await _evaluate_org(org_id)
        except Exception as exc:  # noqa: BLE001 — one org's failure isolated, per §12's job table
            results[org_id] = {"error": str(exc)}
            failed += 1
    return {"organizations": len(org_ids), "failed": failed, "results": results}


async def _evaluate_org(organization_id: str) -> dict:
    org_uuid = uuid.UUID(organization_id)
    async with fresh_worker_session() as db:
        await set_tenant(db, organization_id)

        rules = (
            (await db.execute(select(AlertRule).where(AlertRule.organization_id == org_uuid, AlertRule.active.is_(True))))
            .scalars()
            .all()
        )
        if not rules:
            return {"rules": 0, "dispatched": 0, "skipped_dismissed": 0}

        opportunity_rows = (
            await db.execute(
                select(Opportunity, Trend.name, TrendRelevanceScore.opportunity, Trend.category)
                .join(Trend, Trend.id == Opportunity.trend_id)
                .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
                .where(Opportunity.organization_id == org_uuid)
            )
        ).all()

        dispatched, skipped_dismissed = 0, 0
        for rule in rules:
            for opp, trend_name, opportunity_score, trend_categories in opportunity_rows:
                # BR-008, second half: never fire for an already-dismissed opportunity.
                if opp.status in ("dismissed", "expired"):
                    skipped_dismissed += 1
                    continue

                if not _rule_matches(rule.rule_json, opp.action, opportunity_score, trend_categories):
                    continue

                dispatched_now = await _dispatch(db, rule, opp, trend_name, opportunity_score)
                if dispatched_now:
                    dispatched += 1

        await db.commit()
        return {"rules": len(rules), "dispatched": dispatched, "skipped_dismissed": skipped_dismissed}


def _rule_matches(rule_json: dict, action: str, opportunity_score: float | None, categories: list[str] | None = None) -> bool:
    # An optional category narrows any rule to trends in that category.
    wanted = str(rule_json.get("category") or "").strip().lower()
    if wanted and wanted not in {str(c).strip().lower() for c in (categories or [])}:
        return False
    metric = rule_json.get("metric")
    threshold = rule_json.get("threshold")
    operator = rule_json.get("operator", ">")
    if metric is None and "min_opportunity" in rule_json:
        # The shape the Alert Rules screen saved before it was fixed to send {"metric": "opportunity", ...}: the same
        # condition, "opportunity score of at least this", so rules already saved keep working.
        metric, operator, threshold = "opportunity", ">=", rule_json["min_opportunity"]
    if metric == "opportunity":
        if opportunity_score is None:
            return False
        try:  # rule_json is stored as sent: a threshold of "80" or null must not stop every rule of the organization
            threshold = float(threshold)
        except (TypeError, ValueError):
            return False
        if operator == ">":
            return opportunity_score > threshold
        if operator == ">=":
            return opportunity_score >= threshold
        return False
    if metric == "action":
        return action == rule_json.get("equals")
    return False


async def _dispatch(db, rule: AlertRule, opportunity_row: Opportunity, trend_name: str, opportunity_score: float | None) -> bool:
    """Returns False (no-op) if this exact (rule, opportunity) pair
    already has a history row — belt-and-suspenders alongside the DB's
    own UNIQUE constraint, which is what actually guarantees it under
    concurrent/retried runs.
    """
    existing = await db.scalar(
        select(AlertHistory).where(
            AlertHistory.alert_rule_id == rule.id, AlertHistory.opportunity_id == opportunity_row.id
        )
    )
    if existing is not None:
        return False

    message = f"{trend_name} — {rule.name} (opportunity={opportunity_score}, action={opportunity_row.action})"
    status, message_suffix = await _attempt_channel_delivery(db, rule, message)

    history_row = AlertHistory(
        alert_rule_id=rule.id,
        organization_id=rule.organization_id,
        opportunity_id=opportunity_row.id,
        message=message + message_suffix,
        channel=rule.channel,
        status=status,
    )
    db.add(history_row)
    try:
        await db.flush()
    except IntegrityError:
        # Lost a race against another concurrent evaluation of the same
        # (rule, opportunity) pair — the UNIQUE constraint is what's
        # actually authoritative here, this is just not re-raising for it.
        await db.rollback()
        return False
    return True


async def _attempt_channel_delivery(db, rule: AlertRule, message: str) -> tuple[str, str]:
    if rule.channel == "webhook" and rule.webhook_url:
        # Checked again here, not only when the rule was saved: DNS can change, and rules saved before the check existed.
        problem = await webhook_url_problem(rule.webhook_url)
        if problem:
            return "failed", f" (webhook address not allowed: {problem})"
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.post(rule.webhook_url, json={"message": message})
                response.raise_for_status()
            return "sent", ""
        except Exception as exc:  # noqa: BLE001 — recorded as failed, not raised — one bad webhook shouldn't block the rest
            return "failed", f" (webhook delivery failed: {exc})"
    if rule.channel == "webhook":
        return "failed", " (no webhook_url configured on this rule)"

    # 'email' — real delivery via Resend (app/email.py) once configured;
    # honestly recorded as failed with the reason otherwise, same as the
    # webhook branch above never fakes success either.
    recipients = await org_notification_recipients(db, rule.organization_id)
    if not recipients:
        return "failed", " (no active users to email in this organization)"
    try:
        await send_email(
            recipients,
            subject=f"Trend Intelligence alert — {rule.name}",
            html=f"<p>{html.escape(message)}</p>",
        )
        return "sent", ""
    except EmailNotConfiguredError:
        return "failed", " (email delivery not configured — set RESEND_API_KEY/EMAIL_FROM_ADDRESS)"
    except EmailDeliveryError as exc:
        return "failed", f" (email delivery failed: {exc})"
