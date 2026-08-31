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

Dispatch is real where real infrastructure exists and honest where it
doesn't, same pattern as every other external integration in this
codebase: webhook delivers via a genuine HTTP POST when a rule has a
webhook_url; email has no SMTP integration wired (no credential/
validation gate for it exists yet, same category of gap as Shopify/
Google Trends) and is recorded as 'failed' with that reason, not faked
as sent. Either way the row is written — "appears in Alert history" is
about the notification being recorded, not about delivery succeeding.
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db import fresh_worker_session, set_tenant
from app.jobs import track_job
from app.models import AlertHistory, AlertRule, Opportunity, Organization, Trend, TrendRelevanceScore
from app.worker import celery_app


@celery_app.task(name="app.tasks.alerts.evaluate_alerts_task")
def evaluate_alerts_task() -> dict:
    return asyncio.run(_evaluate_all_orgs())


@track_job("evaluate_alerts")
async def _evaluate_all_orgs() -> dict:
    async with fresh_worker_session() as db:
        org_ids = [str(o) for o in (await db.execute(select(Organization.id))).scalars().all()]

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
                select(Opportunity, Trend.name, TrendRelevanceScore.opportunity)
                .join(Trend, Trend.id == Opportunity.trend_id)
                .join(TrendRelevanceScore, TrendRelevanceScore.id == Opportunity.trend_relevance_score_id)
                .where(Opportunity.organization_id == org_uuid)
            )
        ).all()

        dispatched, skipped_dismissed = 0, 0
        for rule in rules:
            for opp, trend_name, opportunity_score in opportunity_rows:
                # BR-008, second half: never fire for an already-dismissed opportunity.
                if opp.status == "dismissed":
                    skipped_dismissed += 1
                    continue

                if not _rule_matches(rule.rule_json, opp.action, opportunity_score):
                    continue

                dispatched_now = await _dispatch(db, rule, opp, trend_name, opportunity_score)
                if dispatched_now:
                    dispatched += 1

        await db.commit()
        return {"rules": len(rules), "dispatched": dispatched, "skipped_dismissed": skipped_dismissed}


def _rule_matches(rule_json: dict, action: str, opportunity_score: float | None) -> bool:
    metric = rule_json.get("metric")
    if metric == "opportunity":
        if opportunity_score is None:
            return False
        operator = rule_json.get("operator", ">")
        threshold = rule_json.get("threshold")
        if threshold is None:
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
    status, message_suffix = await _attempt_channel_delivery(rule, message)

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


async def _attempt_channel_delivery(rule: AlertRule, message: str) -> tuple[str, str]:
    if rule.channel == "webhook" and rule.webhook_url:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.post(rule.webhook_url, json={"message": message})
                response.raise_for_status()
            return "sent", ""
        except Exception as exc:  # noqa: BLE001 — recorded as failed, not raised — one bad webhook shouldn't block the rest
            return "failed", f" (webhook delivery failed: {exc})"
    if rule.channel == "webhook":
        return "failed", " (no webhook_url configured on this rule)"
    # 'email' — no SMTP integration wired yet, same category of gap as
    # Shopify/Google Trends (app/connectors/): fails loudly/honestly
    # rather than pretending to have sent anything.
    return "failed", " (email delivery not yet wired — see app/tasks/alerts.py)"
