"""Webhook addresses are chosen by clients, and the server POSTs to them (alert rules, demand events). Without a check, a
client could point one at our own network (the cloud metadata address, the database, Redis) and use the server to probe it;
the failure text recorded in the alert history would even say whether a port was open.

So an address is accepted only when it is https, carries no password, uses an ordinary port, and every address its host
resolves to is a public one. It is checked when the rule is saved (a clear message) and again just before each delivery
(DNS can change after the rule was saved).

Pure apart from the DNS lookup, which tests replace; tested in tests/test_webhook_safety.py. Redirects are never followed
(httpx's default), so a public address cannot bounce the request inward.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

ALLOWED_PORTS = (None, 443, 8443)  # [ASSUMPTION] enough for the usual receivers (Slack, Zapier, Make, a client's own server)


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped  # ::ffff:10.0.0.1 is 10.0.0.1
    return addr.is_global and not (addr.is_multicast or addr.is_unspecified)


async def webhook_url_problem(url: str) -> str | None:
    """None when the address is fine to send to, otherwise the reason in a sentence the client can act on."""
    try:
        parts = urlsplit((url or "").strip())
        port = parts.port
    except ValueError:
        return "That is not a valid web address."
    if parts.scheme != "https":
        return "The webhook address must start with https://."
    host = parts.hostname
    if not host:
        return "That is not a valid web address."
    if parts.username or parts.password:
        return "The webhook address cannot contain a username or password."
    if port not in ALLOWED_PORTS:
        return "Webhooks can use the standard https port (443) or 8443."
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except OSError:
        return "We could not find that address. Check the spelling."
    if not found or not all(_is_public(info[4][0]) for info in found):
        return "That address points inside a private network, which webhooks cannot use."
    return None
