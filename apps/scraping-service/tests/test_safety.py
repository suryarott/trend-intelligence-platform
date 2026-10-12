"""Which addresses may be fetched: nothing inside our network, nothing but http(s), only the allowed domains when a list is set."""

from types import SimpleNamespace

import pytest

from app import safety
from app.config import settings
from app.safety import UnsafeTarget, check_syntax, ensure_safe


@pytest.fixture(autouse=True)
def strict(monkeypatch):
    monkeypatch.setattr(settings, "allow_private_hosts", False)


@pytest.mark.parametrize("url, message", [
    ("ftp://site.example/a", "only http and https"),
    ("file:///etc/passwd", "only http and https"),
    ("//site.example/a", "only http and https"),
    ("https://", "no host"),
    ("https://user:secret@site.example/a", "user name or password"),
    ("https://user@site.example/a", "user name or password"),
    ("https://:secret@site.example/a", "user name or password"),
    ("https://site.example:8080/a", "ports 80 and 443"),
    ("http://site.example:22/", "ports 80 and 443"),
    ("https://site.example:notaport/", "invalid port"),
])
def test_an_address_that_breaks_a_plain_rule_is_refused(url, message):
    with pytest.raises(UnsafeTarget, match=message):
        check_syntax(url)


def test_a_normal_address_passes_and_its_host_is_returned_in_lower_case_without_a_trailing_dot():
    assert check_syntax("https://Site.Example./a?b=c") == "site.example"
    assert check_syntax("http://site.example:80/") == "site.example"
    assert check_syntax("https://site.example:443/") == "site.example"


def test_the_allowed_domains_cover_the_domain_and_its_subdomains_but_not_look_alikes(monkeypatch):
    monkeypatch.setattr(settings, "allowed_domains", "Site.example, other.example")
    assert check_syntax("https://site.example/a") == "site.example"
    assert check_syntax("https://www.site.example/a") == "www.site.example"
    for bad in ("https://evilsite.example/a", "https://site.example.evil.test/a", "https://third.example/"):
        with pytest.raises(UnsafeTarget, match="allowed domains"):
            check_syntax(bad)


@pytest.mark.parametrize("host", [
    "127.0.0.1", "127.1.2.3", "10.0.0.5", "172.16.0.9", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "[::1]", "[fe80::1]", "[fc00::1]", "[::ffff:127.0.0.1]", "[::ffff:10.0.0.1]", "[::]",
])
async def test_an_address_inside_our_network_is_refused_even_when_written_as_an_ip(host):
    with pytest.raises(UnsafeTarget, match="not a public address"):
        await ensure_safe(f"https://{host}/latest/meta-data/")


async def test_localhost_by_name_is_refused():
    with pytest.raises(UnsafeTarget, match="not a public address"):
        await ensure_safe("http://localhost/")


async def test_a_public_ip_passes_without_any_lookup():
    assert await ensure_safe("https://93.184.216.34/page") == "93.184.216.34"


async def test_a_host_that_does_not_resolve_is_refused():
    with pytest.raises(UnsafeTarget, match="does not resolve"):
        await ensure_safe("https://no-such-host.invalid/")


async def test_the_test_switch_lets_localhost_through_and_nothing_else_changes(monkeypatch):
    monkeypatch.setattr(settings, "allow_private_hosts", True)
    assert await ensure_safe("http://127.0.0.1:8123/x") == "127.0.0.1"
    with pytest.raises(UnsafeTarget, match="only http and https"):
        await ensure_safe("ftp://127.0.0.1/")


def _answers(monkeypatch, *addresses):
    async def getaddrinfo(host, port, type=0):
        return [(2, 1, 6, "", (a, 0)) for a in addresses]

    monkeypatch.setattr(safety.asyncio, "get_running_loop", lambda: SimpleNamespace(getaddrinfo=getaddrinfo))


async def test_a_name_is_fetched_only_when_every_address_it_resolves_to_is_public(monkeypatch):
    _answers(monkeypatch, "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")
    assert await ensure_safe("https://site.example/a") == "site.example"
    _answers(monkeypatch, "93.184.216.34", "10.0.0.5")  # one private answer is enough to refuse (a name that also points inside our network)
    with pytest.raises(UnsafeTarget, match="not a public address"):
        await ensure_safe("https://site.example/a")
    _answers(monkeypatch, "fe80::1%eth0")  # an IPv6 answer with a zone is read, and it is link-local
    with pytest.raises(UnsafeTarget, match="not a public address"):
        await ensure_safe("https://site.example/a")
    _answers(monkeypatch)
    with pytest.raises(UnsafeTarget, match="not a public address"):
        await ensure_safe("https://site.example/a")
