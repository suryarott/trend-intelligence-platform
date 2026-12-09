"""Sends the weekly brief (app/digest_text.py) to each of a client's chat destinations (migration 0102): Slack and WhatsApp.

Used by the weekly report job (app/tasks/reports.py) and by the Reports page's "Send test" (app/routers/reports.py). One destination
failing never stops the others or the email: each outcome is returned as a row for generated_reports.channel_status, with the reason.
Expects the caller to have set the tenant on the session (RLS).
"""

from __future__ import annotations

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crypto import decrypt
from app.digest_text import Brief, slack_text, whatsapp_params
from app.models import DigestDestination, User
from app.slack import SlackDeliveryError, send_slack
from app.whatsapp import WhatsAppDeliveryError, WhatsAppNotConfiguredError, send_whatsapp

# What a send can fail with and still let the rest go out: the channel's own refusals and the network. Anything else is a bug and
# is raised.
_DELIVERY_ERRORS = (SlackDeliveryError, WhatsAppDeliveryError, WhatsAppNotConfiguredError, httpx.HTTPError)


async def destinations(db: AsyncSession) -> list[DigestDestination]:
    """The organization's Slack channels, and the WhatsApp numbers of users still active in it (each their owner's own, migration 0112)."""
    query = (
        select(DigestDestination)
        .outerjoin(User, User.id == DigestDestination.user_id)
        .where(or_(DigestDestination.kind != "whatsapp", User.status == "active"))
        .order_by(DigestDestination.created_at)
    )
    return list((await db.execute(query)).scalars().all())


async def _send(kind: str, target: str, brief: Brief) -> None:
    if kind == "slack":
        await send_slack(target, slack_text(brief))
    elif kind == "whatsapp":
        await send_whatsapp(target, whatsapp_params(brief))
    else:
        raise ValueError(f"unknown digest destination kind {kind!r}")


async def deliver_one(destination: DigestDestination, brief: Brief) -> dict:
    """{"kind", "hint", "status": "sent" | "failed", "error"} for one destination; never raises for a delivery failure."""
    outcome = {"kind": destination.kind, "hint": destination.target_hint}
    try:
        target = decrypt(destination.target_encrypted)
    except RuntimeError as exc:  # no INTEGRATION_ENCRYPTION_KEY, or it changed since the address was saved (app/crypto.py)
        return {**outcome, "status": "failed", "error": str(exc)[:300]}
    try:
        await _send(destination.kind, target, brief)
    except _DELIVERY_ERRORS as exc:
        return {**outcome, "status": "failed", "error": str(exc)[:300]}
    return {**outcome, "status": "sent", "error": None}


async def deliver_all(db: AsyncSession, brief: Brief) -> list[dict] | None:
    """Every destination's outcome, in the order they were added; None when the client has none (nothing to record)."""
    found = await destinations(db)
    if not found:
        return None
    return [await deliver_one(d, brief) for d in found]
