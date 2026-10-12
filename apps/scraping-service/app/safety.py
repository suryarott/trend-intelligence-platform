"""Which URLs the service may fetch. It runs inside our network and fetches whatever address it is given, so without this a caller could
point it at the cloud metadata address (169.254.169.254), the database or any other internal service.

Rules: http or https only, no credentials in the URL, port 80 or 443, a host that resolves only to public addresses, and the host inside
`allowed_domains` when that list is set. Redirects are checked again by the fetcher (follow_redirects="safe").

Known limit: the address is resolved here and again by the fetcher or the proxy, so a host that changes its answer between the two (DNS
rebinding) is not caught here; with a proxy configured the proxy does the second lookup and cannot reach our network.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from app.config import settings

_PORTS = {None, 80, 443}


class UnsafeTarget(ValueError):
    pass


def _public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 is 127.0.0.1
    return ip.is_global and not ip.is_multicast


def _domain_ok(host: str) -> bool:
    allowed = [d.strip().lower().lstrip(".") for d in settings.allowed_domains.split(",") if d.strip()]
    return not allowed or any(host == d or host.endswith("." + d) for d in allowed)


def check_syntax(url: str) -> str:
    """The host of a URL that passes every rule that needs no lookup; raises UnsafeTarget otherwise."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise UnsafeTarget("only http and https addresses can be fetched")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeTarget("the address has no host")
    if parts.username or parts.password:
        raise UnsafeTarget("an address with a user name or password is not allowed")
    try:
        port = parts.port
    except ValueError:
        raise UnsafeTarget("the address has an invalid port") from None
    if not settings.allow_private_hosts and port not in _PORTS:
        raise UnsafeTarget("only ports 80 and 443 can be fetched")
    if not _domain_ok(host):
        raise UnsafeTarget(f"{host} is not in the list of allowed domains")
    if not settings.allow_private_hosts:
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            literal = None  # a name: ensure_safe looks it up
        if literal is not None and not _public(literal):
            raise UnsafeTarget(f"{host} is not a public address")
    return host


async def ensure_safe(url: str) -> str:
    """Like check_syntax, and the host must resolve only to public addresses. Returns the host."""
    host = check_syntax(url)
    if settings.allow_private_hosts:
        return host
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise UnsafeTarget(f"{host} does not resolve") from None
    addresses = {ipaddress.ip_address(str(info[4][0]).split("%")[0]) for info in infos}  # an IPv6 answer may carry a zone ("fe80::1%eth0")
    if not addresses or not all(_public(a) for a in addresses):
        raise UnsafeTarget(f"{host} is not a public address")
    return host
