"""Real email delivery via Resend's REST API (2026-09-24 addition).

Replaces the honest-failure stub app/tasks/alerts.py and
app/tasks/reports.py previously used for the 'email' channel — same "fail
loudly, don't fake success" convention as every other integration in this
codebase (Shopify, Clerk): with no RESEND_API_KEY/EMAIL_FROM_ADDRESS
configured, send_email() raises EmailNotConfiguredError rather than
silently no-opping or pretending to have sent anything.

A plain httpx POST rather than the `resend` SDK — one endpoint, no other
Resend API surface this codebase needs, not worth a dependency for.
"""

from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import User

_RESEND_API_URL = "https://api.resend.com/emails"


class EmailNotConfiguredError(Exception):
    """RESEND_API_KEY / EMAIL_FROM_ADDRESS not set — distinct from a real
    delivery failure so callers can record a more specific reason."""


class EmailDeliveryError(Exception):
    """Resend rejected or failed to deliver the request."""


def app_url(path: str) -> str:
    """An absolute link into the web app for an email: WEB_APP_URL, else the first CORS origin (the web app on a real deployment)."""
    base = (settings.web_app_url or settings.cors_allowed_origins.split(",")[0]).strip().rstrip("/")
    return f"{base}/{path.lstrip('/')}"


async def send_email(to: list[str], subject: str, html: str) -> None:
    if not settings.resend_api_key or not settings.email_from_address:
        raise EmailNotConfiguredError("RESEND_API_KEY / EMAIL_FROM_ADDRESS not configured")
    if not to:
        raise EmailDeliveryError("no recipients")

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            _RESEND_API_URL,
            headers={"Authorization": f"Bearer {settings.resend_api_key}"},
            json={"from": settings.email_from_address, "to": to, "subject": subject, "html": html},
        )
    if response.status_code >= 400:
        raise EmailDeliveryError(f"Resend {response.status_code}: {response.text}")


async def org_notification_recipients(db: AsyncSession, organization_id, wants: str) -> list[str]:
    """The emails of the org's active users who want this kind of email —
    wants: "email_alerts" or "email_reports", each user's own choice
    (migration 0111, on by default). Any role, not just editors, since
    these are informational rather than gated behind CLIENT_EDITOR_ROLES
    the way act/dismiss/feedback are. Relies on the caller already having called set_tenant() for this
    org (both call sites — app/tasks/alerts.py, app/tasks/reports.py —
    already do, for their own RLS-protected queries on the same session).
    """
    rows = (
        await db.execute(
            select(User.email).where(User.organization_id == organization_id, User.status == "active", getattr(User, wants).is_(True))
        )
    ).scalars().all()
    return list(rows)
