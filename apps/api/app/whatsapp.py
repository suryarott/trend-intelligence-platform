"""The weekly brief on WhatsApp through Meta's WhatsApp Cloud API (owner's choice, 2026-11-22: direct from Meta, no reseller).

WhatsApp only lets a business start a conversation with a message template Meta has approved, so the brief is sent as the
`weekly_buy_brief` template (text in docs/WHATSAPP_TEMPLATE.md) with five body parameters from app/digest_text.py. Free text is not
possible here.

Same "fail loudly" convention as app/email.py: with no WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID, send_whatsapp() raises
WhatsAppNotConfiguredError rather than pretending to have sent anything; Meta's refusals raise WhatsAppDeliveryError with its reason.
"""

from __future__ import annotations

import re

import httpx

from app.config import settings

_GRAPH_URL = "https://graph.facebook.com/{version}/{phone_number_id}/messages"
_TIMEOUT_SECONDS = 10.0
_E164 = re.compile(r"^\+[1-9]\d{7,14}$")


class WhatsAppNotConfiguredError(Exception):
    """WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID not set: distinct from a real delivery failure."""


class WhatsAppDeliveryError(Exception):
    """Meta refused or failed the message."""


def normalize_phone(raw: str) -> str:
    """"+91 98765-43210" -> "+919876543210". Raises ValueError unless the result is an international (E.164) number."""
    phone = re.sub(r"[\s\-().]", "", raw or "")
    if not _E164.match(phone):
        raise ValueError("Enter the number with its country code, for example +1 415 555 0123 or +91 98765 43210.")
    return phone


def phone_hint(phone: str) -> str:
    """The masked number the Reports page shows: country code and last 4 digits, "+91 ••••••4321"."""
    return f"{phone[:3]} ••••••{phone[-4:]}"


def _template_payload(phone: str, params: list[str]) -> dict:
    return {
        "messaging_product": "whatsapp",
        "to": phone.lstrip("+"),
        "type": "template",
        "template": {
            "name": settings.whatsapp_template_name,
            "language": {"code": settings.whatsapp_template_language},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in params]}],
        },
    }


async def send_whatsapp(phone: str, params: list[str]) -> None:
    """Send the brief template to one E.164 number."""
    if not settings.whatsapp_access_token or not settings.whatsapp_phone_number_id:
        raise WhatsAppNotConfiguredError("WHATSAPP_ACCESS_TOKEN / WHATSAPP_PHONE_NUMBER_ID not configured")
    if not params or not all(p.strip() for p in params):
        raise WhatsAppDeliveryError("every template parameter needs text")
    url = _GRAPH_URL.format(version=settings.whatsapp_graph_api_version, phone_number_id=settings.whatsapp_phone_number_id)
    async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
        response = await client.post(
            url,
            headers={"Authorization": f"Bearer {settings.whatsapp_access_token}"},
            json=_template_payload(normalize_phone(phone), params),
        )
    if response.status_code >= 400:
        raise WhatsAppDeliveryError(f"WhatsApp {response.status_code}: {response.text[:300]}")
