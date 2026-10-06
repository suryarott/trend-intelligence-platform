"""Webhook addresses clients may use (app/webhook_safety.py): https only, no credentials, an ordinary port, and a host that
resolves only to public addresses, so a webhook cannot be used to probe the server's own network. DNS is replaced by a table."""

import socket

import pytest

from app import webhook_safety


@pytest.fixture
def dns(monkeypatch):
    """host -> the addresses it resolves to (an IP literal resolves to itself); an unknown host does not resolve."""
    table: dict[str, list[str]] = {}

    async def fake_getaddrinfo(self, host, port, **kwargs):
        ips = table.get(host) or ([host] if host.replace(".", "").replace(":", "").replace("%", "").isalnum() and (host[0].isdigit() or ":" in host) else None)
        if ips is None:
            raise socket.gaierror("not found")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in ips]

    monkeypatch.setattr("asyncio.unix_events._UnixSelectorEventLoop.getaddrinfo", fake_getaddrinfo, raising=False)
    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", fake_getaddrinfo)
    return table


async def test_a_public_https_address_is_fine(dns):
    dns["hooks.example.com"] = ["93.184.216.34"]
    assert await webhook_safety.webhook_url_problem("https://hooks.example.com/abc?x=1") is None
    assert await webhook_safety.webhook_url_problem("https://hooks.example.com:8443/abc") is None
    assert await webhook_safety.webhook_url_problem("  https://93.184.216.34/hook  ") is None  # a public IP literal


@pytest.mark.parametrize("url", ["http://hooks.example.com/abc", "ftp://hooks.example.com/", "hooks.example.com/abc", "", "   "])
async def test_only_https_is_accepted(dns, url):
    dns["hooks.example.com"] = ["93.184.216.34"]
    assert await webhook_safety.webhook_url_problem(url) is not None


@pytest.mark.parametrize("url,reason", [
    ("https://user:pass@hooks.example.com/abc", "username or password"),
    ("https://hooks.example.com:5432/abc", "standard https port"),
    ("https://hooks.example.com:99999/abc", "not a valid web address"),
    ("https:///abc", "not a valid web address"),
])
async def test_credentials_odd_ports_and_malformed_addresses_are_refused_with_a_reason(dns, url, reason):
    dns["hooks.example.com"] = ["93.184.216.34"]
    assert reason in (await webhook_safety.webhook_url_problem(url) or "")


@pytest.mark.parametrize("ip", [
    "127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "::1", "fd00::1", "fe80::1", "::ffff:10.0.0.1", "::ffff:127.0.0.1",
])
async def test_an_address_that_is_not_public_is_refused_even_as_a_literal(dns, ip):
    literal = f"[{ip}]" if ":" in ip else ip
    assert "private network" in (await webhook_safety.webhook_url_problem(f"https://{literal}/hook") or "")


async def test_a_name_that_resolves_inside_the_network_is_refused_and_so_is_a_mixed_answer(dns):
    dns["internal.example.com"] = ["10.1.2.3"]
    dns["mixed.example.com"] = ["93.184.216.34", "169.254.169.254"]  # one good address and one bad: any bad one refuses
    assert "private network" in (await webhook_safety.webhook_url_problem("https://internal.example.com/x") or "")
    assert "private network" in (await webhook_safety.webhook_url_problem("https://mixed.example.com/x") or "")


async def test_a_name_that_does_not_resolve_says_so(dns):
    assert "could not find" in (await webhook_safety.webhook_url_problem("https://nope.example.com/x") or "")
