"""§26/§27.13 Alerts screen — CRUD on alert_rules plus a read of
alert_history. Named `alerts.py` same as app/tasks/alerts.py (the Celery
job that actually evaluates these rules) — different layer, same
resource, no import collision since nothing here imports the task module
or vice versa. Tenant-scoped (RLS on both tables — app/models.py's module
docstring), so every query is implicitly narrowed to the caller's own org.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CLIENT_EDITOR_ROLES, CurrentUser, get_current_user, require_role
from app.db import get_db
from app.models import AlertHistory, AlertRule
from app.slack import slack_hint, slack_url_problem
from app.webhook_safety import webhook_url_problem

router = APIRouter(prefix="/alerts", tags=["alerts"])

_VALID_CHANNELS = {"webhook", "email", "slack"}  # slack: a Slack incoming webhook, sent in the text Slack reads


class AlertRuleResponse(BaseModel):
    id: uuid.UUID
    name: str
    rule_json: dict
    channel: str
    webhook_url: str | None
    active: bool
    created_at: str

    class Config:
        from_attributes = True


class AlertRuleCreateRequest(BaseModel):
    name: str
    # §27.13 examples: {"metric": "opportunity", "operator": ">",
    # "threshold": 80} or {"metric": "action", "equals": "ACT NOW"} —
    # validated shape-wise (not value-wise) here; app/tasks/alerts.py's
    # _rule_matches() is the actual interpreter and silently no-ops on an
    # unrecognized metric, so a malformed rule fails safe, never loudly.
    rule_json: dict
    channel: str
    webhook_url: str | None = None

    @field_validator("channel")
    @classmethod
    def _channel_known(cls, v: str) -> str:
        if v not in _VALID_CHANNELS:
            raise ValueError(f"channel must be one of {sorted(_VALID_CHANNELS)}")
        return v


class AlertRuleUpdateRequest(BaseModel):
    name: str | None = None
    rule_json: dict | None = None
    channel: str | None = None
    webhook_url: str | None = None
    active: bool | None = None

    @field_validator("channel")
    @classmethod
    def _channel_known(cls, v: str | None) -> str | None:
        if v is not None and v not in _VALID_CHANNELS:
            raise ValueError(f"channel must be one of {sorted(_VALID_CHANNELS)}")
        return v


class AlertHistoryResponse(BaseModel):
    id: uuid.UUID
    alert_rule_id: uuid.UUID
    opportunity_id: uuid.UUID
    message: str
    channel: str
    status: str
    dispatched_at: str

    class Config:
        from_attributes = True


def _to_response(rule: AlertRule) -> AlertRuleResponse:
    return AlertRuleResponse(
        id=rule.id,
        name=rule.name,
        rule_json=rule.rule_json,
        channel=rule.channel,
        # A Slack address is a secret anyone holding it can post with: shown masked, as on the Reports page.
        webhook_url=slack_hint(rule.webhook_url) if rule.channel == "slack" and rule.webhook_url else rule.webhook_url,
        active=rule.active,
        created_at=rule.created_at.isoformat(),
    )


@router.get("", response_model=list[AlertRuleResponse])
async def list_alert_rules(
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AlertRuleResponse]:
    rules = (await db.execute(select(AlertRule).order_by(AlertRule.created_at.desc()))).scalars().all()
    return [_to_response(r) for r in rules]


async def _check_webhook_address(channel: str, webhook_url: str | None) -> None:
    """A webhook address is where the server will POST: it must be https and public (app/webhook_safety.py)."""
    if channel == "slack":
        problem = slack_url_problem(webhook_url or "") or await webhook_url_problem(webhook_url or "")
        if problem:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)
    if channel == "webhook" and webhook_url:
        problem = await webhook_url_problem(webhook_url)
        if problem:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=problem)


@router.post("", response_model=AlertRuleResponse, status_code=status.HTTP_201_CREATED)
async def create_alert_rule(
    payload: AlertRuleCreateRequest,
    # §34: "Configure alerts/reports" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AlertRuleResponse:
    """§27.13 "+ New Alert Rule". webhook channel without a webhook_url is
    accepted (not rejected) — app/tasks/alerts.py already records that as
    a 'failed' dispatch with an honest reason rather than crashing the
    evaluation cycle, same tolerance as every other optional integration
    field in this codebase.
    """
    await _check_webhook_address(payload.channel, payload.webhook_url)
    rule = AlertRule(
        organization_id=current_user.organization_id,
        name=payload.name,
        rule_json=payload.rule_json,
        channel=payload.channel,
        webhook_url=payload.webhook_url,
    )
    db.add(rule)
    await db.commit()
    # No db.refresh(): RLS + SET LOCAL is transaction-scoped (app/db.py)
    # and would block a refresh's fresh SELECT after commit — same reason
    # every other router in this codebase skips it post-commit.
    return _to_response(rule)


async def _get_own_rule(rule_id: uuid.UUID, db: AsyncSession) -> AlertRule:
    rule = await db.get(AlertRule, rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert rule not found")
    return rule


@router.put("/{rule_id}", response_model=AlertRuleResponse)
async def update_alert_rule(
    rule_id: uuid.UUID,
    payload: AlertRuleUpdateRequest,
    # §34: "Configure alerts/reports" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> AlertRuleResponse:
    """§27.13 "[Edit]" — also how a rule gets toggled active/inactive
    (`active` is just another field here, no separate endpoint for it)."""
    rule = await _get_own_rule(rule_id, db)
    changes = payload.model_dump(exclude_unset=True)
    if "channel" in changes or "webhook_url" in changes:
        await _check_webhook_address(changes.get("channel", rule.channel), changes.get("webhook_url", rule.webhook_url))
    for field, value in changes.items():
        setattr(rule, field, value)
    await db.commit()
    return _to_response(rule)


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_alert_rule(
    rule_id: uuid.UUID,
    # §34: "Configure alerts/reports" is client_admin + client_manager, not viewer.
    current_user: CurrentUser = Depends(require_role(*CLIENT_EDITOR_ROLES)),
    db: AsyncSession = Depends(get_db),
) -> None:
    """§27.13 "[Del]". alert_history rows for this rule are left in place
    (no cascade) — a fired notification already happened and stays part
    of the record even after the rule that caused it is deleted; only the
    FK's ON DELETE behavior would need to permit that, which migration
    0012 leaves at the default RESTRICT — so a rule with history can't
    actually be deleted yet. [NOT YET IMPLEMENTED]: soft-delete or a
    cascade choice, whichever the product decides; documented here rather
    than silently deferred.
    """
    rule = await _get_own_rule(rule_id, db)
    await db.delete(rule)
    await db.commit()


@router.get("/history", response_model=list[AlertHistoryResponse])
async def list_alert_history(
    limit: int = Query(50, ge=1, le=200),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[AlertHistoryResponse]:
    """§27.13 "History: ... sent 2h ago"."""
    rows = (
        (
            await db.execute(
                select(AlertHistory).order_by(AlertHistory.dispatched_at.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        AlertHistoryResponse(
            id=h.id,
            alert_rule_id=h.alert_rule_id,
            opportunity_id=h.opportunity_id,
            message=h.message,
            channel=h.channel,
            status=h.status,
            dispatched_at=h.dispatched_at.isoformat(),
        )
        for h in rows
    ]
